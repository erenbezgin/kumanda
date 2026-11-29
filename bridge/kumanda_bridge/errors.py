"""Session-level errors shared by the manager, adapters and the WebSocket layer."""


class SessionNotFound(KeyError):
    pass


class SessionBusy(RuntimeError):
    """A prompt is already running in this session."""


class SessionClosed(RuntimeError):
    pass


class AgentStartError(RuntimeError):
    """The agent process could not be started."""
