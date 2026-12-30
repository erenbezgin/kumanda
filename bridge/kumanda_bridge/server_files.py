"""The ``files/*`` methods (TASARIM.md §3.1, §4).

Reading works without the switch. Every change asks ``require_file_changes``
(switch, loopback peer, not elevated) when the request arrives and again in the
worker thread, right before the disk is touched.
"""

from __future__ import annotations

import threading
from collections.abc import Awaitable, Callable
from functools import partial
from typing import TYPE_CHECKING, Any

from . import files, gitview, gitwrite
from . import schema as s
from .config import is_path_allowed
from .server_common import Operation, operation

if TYPE_CHECKING:
    from .server import ClientConnection

Handler = Callable[[dict[str, Any]], Awaitable[Any]]


def _string(params: dict[str, Any], key: str) -> str:
    value = params.get(key)
    if not isinstance(value, str):
        raise s.RpcError(s.INVALID_PARAMS, f"{key} bir metin olmalı")
    return value


def _count(params: dict[str, Any], key: str) -> int:
    value = params.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise s.RpcError(s.INVALID_PARAMS, f"{key} negatif olmayan bir tam sayı olmalı")
    return value


def _base_version(params: dict[str, Any]) -> str | None:
    """Must be present: leaving it out must not mean "create a new file"."""
    value = params.get("baseVersion", 0)
    if value is not None and not isinstance(value, str):
        raise s.RpcError(s.INVALID_PARAMS, "baseVersion bir metin ya da null olmalı")
    return value


def _writer(name: str) -> Callable[..., Any]:
    function = getattr(files, name, None)
    if function is None:
        raise files.FileOperationFailed("io", "Bu köprü sürümünde dosya değiştirme yok")
    return function


def handlers(client: ClientConnection) -> dict[str, Handler]:
    features = client.bridge.features
    conn_id, peer = client.conn.id, client.peer_host
    ctx, audit = features.ctx, features.audit

    def require() -> None:
        features.require_file_changes(peer)

    def require_connected() -> None:
        """Nothing changes for a connection that is gone or signed in with an old token."""
        if conn_id not in features.connections or not client.token_current():
            raise files.FileOperationFailed("io", "Bağlantı kapandı")

    async def change(work: Callable[[], Any]) -> Any:
        def checked() -> Any:
            require()  # again: the switch may have gone off while we waited for a thread
            require_connected()  # or the client went away, or its token was rotated
            return work()

        return await features.disk(checked)

    # ------------------------------------------------------------- reading

    async def list_(params: dict[str, Any]) -> Any:
        path = params.get("path")
        with operation(audit, s.M_FILES_LIST, conn_id, path):
            return await features.disk(partial(files.list_dir, ctx, path))

    async def stat(params: dict[str, Any]) -> Any:
        path = params.get("path")
        with operation(audit, s.M_FILES_STAT, conn_id, path):
            return await features.disk(partial(files.stat, ctx, path))

    async def read(params: dict[str, Any]) -> Any:
        path = params.get("path")
        with operation(audit, s.M_FILES_READ, conn_id, path, log_ok=True) as op:
            result = await features.disk(partial(files.read_text, ctx, path))
            op.path, op.detail = result["path"], {"size": result["size"]}
            return result

    async def search(params: dict[str, Any]) -> Any:
        path, query = params.get("path"), params.get("query")
        # Before the first await: a newer search, or the disconnect, cancels this one.
        previous = features.searches.get(conn_id)
        if previous is not None:
            previous.set()
        cancel = threading.Event()
        if conn_id in features.connections:
            features.searches[conn_id] = cancel
        else:
            cancel.set()
        with operation(audit, s.M_FILES_SEARCH, conn_id, path, log_ok=True) as op:
            result = await features.disk(partial(
                files.search, ctx, path, query, params.get("in"), params.get("caseSensitive", False), cancel))
            op.detail = {"length": len(query), "matches": len(result["matches"])}
            return result

    async def download(params: dict[str, Any]) -> Any:
        path, offset = params.get("path"), params.get("offset")
        first = type(offset) is int and offset == 0  # one row per download, not per chunk
        with operation(audit, s.M_FILES_DOWNLOAD, conn_id, path, log_ok=first) as op:
            result = await features.disk(partial(
                files.read_chunk, ctx, path, offset, params.get("length"), params.get("version")))
            op.detail = {"size": result["size"]}
            return result

    # ------------------------------------------------------------ changing

    async def write(params: dict[str, Any]) -> Any:
        with operation(audit, s.M_FILES_WRITE, conn_id, params.get("path")) as op:
            require()
            work = partial(
                _writer("write_text"), ctx, _string(params, "path"), _string(params, "text"),
                _string(params, "encoding"), _string(params, "eol"), _base_version(params))
            op.start()
            result = await change(work)
            op.path, op.detail = result["path"], {"size": result["size"]}
            return result

    async def create_folder(params: dict[str, Any]) -> Any:
        with operation(audit, s.M_FILES_CREATE_FOLDER, conn_id, params.get("path")) as op:
            require()
            work = partial(_writer("create_folder"), ctx, _string(params, "path"))
            op.start()
            result = await change(work)
            op.path = result["path"]
            return result

    async def delete(params: dict[str, Any]) -> Any:
        with operation(audit, s.M_FILES_DELETE, conn_id, params.get("path")) as op:
            require()
            version, items = params.get("version"), params.get("items")
            if version is not None:
                version = _string(params, "version")
            if items is not None:
                items = _count(params, "items")
            work = partial(_writer("delete"), ctx, _string(params, "path"), version, items)
            op.start()
            result = await change(work)
            op.detail = None if items is None else {"items": items}
            return result

    # ------------------------------------------------------------- uploads

    def target(upload_id: object) -> str | None:
        return features.uploading.get(conn_id, {}).get(upload_id) if isinstance(upload_id, str) else None

    async def upload_begin(params: dict[str, Any]) -> Any:
        with operation(audit, s.M_FILES_UPLOAD_BEGIN, conn_id, params.get("path")) as op:
            require()
            path, size, base = _string(params, "path"), _count(params, "size"), _base_version(params)
            async with features.upload_lock:
                require_connected()
                work = partial(features.uploads.begin, conn_id, path, size, base)
                op.start()
                result = await change(work)
                features.uploading.setdefault(conn_id, {})[result["uploadId"]] = path
            op.detail = {"size": size}
            return result

    async def upload_chunk(params: dict[str, Any]) -> Any:
        with operation(audit, s.M_FILES_UPLOAD_CHUNK, conn_id, target(params.get("uploadId"))):
            require()
            upload_id, offset = _string(params, "uploadId"), _count(params, "offset")
            data = _string(params, "data")
            async with features.upload_lock:
                require_connected()
                return await change(partial(features.uploads.chunk, conn_id, upload_id, offset, data))

    async def upload_commit(params: dict[str, Any]) -> Any:
        with operation(audit, s.M_FILES_UPLOAD_COMMIT, conn_id, target(params.get("uploadId"))) as op:
            require()
            upload_id, sha256 = _string(params, "uploadId"), _string(params, "sha256")
            async with features.upload_lock:
                require_connected()
                work = partial(features.uploads.commit, conn_id, upload_id, sha256)
                op.start()
                result = await change(work)
                features.uploading.get(conn_id, {}).pop(upload_id, None)
            op.path = result.get("path", op.path)
            op.detail = {"size": result.get("size")}
            return result

    async def upload_abort(params: dict[str, Any]) -> Any:
        """Only removes what was staged, so it works with the switch off too."""
        with operation(audit, s.M_FILES_UPLOAD_ABORT, conn_id, target(params.get("uploadId"))):
            upload_id = _string(params, "uploadId")
            async with features.upload_lock:
                await features.disk(partial(features.uploads.abort, conn_id, upload_id))
                features.uploading.get(conn_id, {}).pop(upload_id, None)
            return {}

    # ----------------------------------------------------------- git changes

    async def repository(action: str, params: dict[str, Any], work: Callable[[str, str], Any]) -> Any:
        git = gitview.find_git()
        if git is None:
            raise s.RpcError(s.GIT_FAILED, "git bulunamadı (PATH'te yok)")
        path = _string(params, "path")
        with operation(audit, action, conn_id, path) as op:
            require()
            op.start()
            try:
                async with features.git_lock:  # one change at a time: git locks its index
                    return await change(lambda: work(git, gitview.repo_root(git, path, ctx.roots)))
            except gitview.NotARepository as e:
                raise s.RpcError(s.NOT_A_REPOSITORY, str(e)) from e
            except gitview.GitError as e:
                raise s.RpcError(s.GIT_FAILED, str(e)) from e

    async def git_commit(params: dict[str, Any]) -> Any:
        return await repository(s.M_GIT_COMMIT, params, lambda git, root: gitwrite.commit(
            git, root, files=params.get("files"), message=params.get("message"), head=params.get("head"), ctx=ctx))

    async def worktree_add(params: dict[str, Any]) -> Any:
        return await repository(s.M_GIT_WORKTREE_ADD, params, lambda git, root: gitwrite.add_worktree(
            git, root, params.get("name")))

    async def worktree_remove(params: dict[str, Any]) -> Any:
        in_use = client.bridge.manager.open_folders()  # read here, on the event loop

        def work(git: str, root: str) -> Any:
            if any(is_path_allowed(folder, [root]) for folder in in_use):
                raise gitview.GitError("Bu kopyada açık bir oturum var; önce onu kapat.")
            return gitwrite.remove_worktree(git, root)

        return await repository(s.M_GIT_WORKTREE_REMOVE, params, work)

    return {
        s.M_GIT_COMMIT: git_commit,
        s.M_GIT_WORKTREE_ADD: worktree_add,
        s.M_GIT_WORKTREE_REMOVE: worktree_remove,
        s.M_FILES_LIST: list_,
        s.M_FILES_STAT: stat,
        s.M_FILES_READ: read,
        s.M_FILES_SEARCH: search,
        s.M_FILES_DOWNLOAD: download,
        s.M_FILES_WRITE: write,
        s.M_FILES_CREATE_FOLDER: create_folder,
        s.M_FILES_DELETE: delete,
        s.M_FILES_UPLOAD_BEGIN: upload_begin,
        s.M_FILES_UPLOAD_CHUNK: upload_chunk,
        s.M_FILES_UPLOAD_COMMIT: upload_commit,
        s.M_FILES_UPLOAD_ABORT: upload_abort,
    }
