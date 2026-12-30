/// The first minutes with the app, in four short pages.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../l10n/strings.dart';
import '../state/app_settings.dart';

class GuideScreen extends ConsumerStatefulWidget {
  const GuideScreen({super.key, this.onDone});

  /// Null for the first run: then the guide only marks itself as seen.
  final VoidCallback? onDone;

  @override
  ConsumerState<GuideScreen> createState() => _GuideScreenState();
}

class _GuideScreenState extends ConsumerState<GuideScreen> {
  final _pages = PageController();
  int _page = 0;

  @override
  void dispose() {
    _pages.dispose();
    super.dispose();
  }

  void _finish() {
    ref.read(appSettingsProvider.notifier).setGuideSeen();
    widget.onDone?.call();
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final pages = [
      (Icons.phonelink, S.guideWelcomeTitle, S.guideWelcomeBody),
      (Icons.link, S.guideConnectTitle, S.guideConnectBody),
      (Icons.verified_user_outlined, S.guideApproveTitle, S.guideApproveBody),
      (Icons.record_voice_over_outlined, S.guideTalkTitle, S.guideTalkBody),
    ];
    final last = _page == pages.length - 1;
    return Scaffold(
      body: SafeArea(
        child: Column(
          children: [
            Align(
              alignment: AlignmentDirectional.centerEnd,
              child: TextButton(onPressed: _finish, child: Text(S.guideSkip)),
            ),
            Expanded(
              child: PageView(
                controller: _pages,
                onPageChanged: (page) => setState(() => _page = page),
                children: [
                  for (final (icon, title, body) in pages)
                    Center(
                      child: SingleChildScrollView(
                        padding: const EdgeInsets.all(32),
                        child: Column(
                          children: [
                            Icon(icon, size: 72, color: theme.colorScheme.primary),
                            const SizedBox(height: 24),
                            Text(title, textAlign: TextAlign.center, style: theme.textTheme.headlineSmall),
                            const SizedBox(height: 16),
                            Text(body, textAlign: TextAlign.center, style: theme.textTheme.bodyLarge),
                          ],
                        ),
                      ),
                    ),
                ],
              ),
            ),
            Row(
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                for (var i = 0; i < pages.length; i++)
                  Container(
                    width: i == _page ? 20 : 8,
                    height: 8,
                    margin: const EdgeInsets.all(4),
                    decoration: BoxDecoration(
                      color: i == _page ? theme.colorScheme.primary : theme.colorScheme.outlineVariant,
                      borderRadius: BorderRadius.circular(4),
                    ),
                  ),
              ],
            ),
            Padding(
              padding: const EdgeInsets.all(24),
              child: FilledButton(
                style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(52)),
                onPressed: last
                    ? _finish
                    : () => _pages.nextPage(duration: const Duration(milliseconds: 250), curve: Curves.easeOut),
                child: Text(last ? S.guideStart : S.guideNext),
              ),
            ),
          ],
        ),
      ),
    );
  }
}
