/// Light and dark Material 3 themes, and the colors that carry a meaning:
/// yellow waits for you, green is done, blue is working. Nothing else is colored.
library;

import 'package:flutter/material.dart';

ThemeData buildTheme(Brightness brightness) {
  final scheme = ColorScheme.fromSeed(seedColor: const Color(0xFF3D7BF7), brightness: brightness);
  return ThemeData(
    colorScheme: scheme,
    useMaterial3: true,
    extensions: [brightness == Brightness.dark ? StatusColors.dark : StatusColors.light],
    inputDecorationTheme: const InputDecorationTheme(border: OutlineInputBorder()),
    snackBarTheme: const SnackBarThemeData(behavior: SnackBarBehavior.floating),
  );
}

/// A tinted surface and a text color readable on it (and on the plain background).
class StatusColor {
  const StatusColor(this.surface, this.text);

  final Color surface;
  final Color text;

  static StatusColor lerp(StatusColor a, StatusColor b, double t) =>
      StatusColor(Color.lerp(a.surface, b.surface, t)!, Color.lerp(a.text, b.text, t)!);
}

class StatusColors extends ThemeExtension<StatusColors> {
  const StatusColors({required this.waiting, required this.done, required this.working, required this.failed});

  static const dark = StatusColors(
    waiting: StatusColor(Color(0xFF332808), Color(0xFFF5C451)),
    done: StatusColor(Color(0xFF122E1D), Color(0xFF6FD08C)),
    working: StatusColor(Color(0xFF142744), Color(0xFF8DB8FF)),
    failed: StatusColor(Color(0xFF3D1614), Color(0xFFFFB4AB)),
  );

  static const light = StatusColors(
    waiting: StatusColor(Color(0xFFFFF1CC), Color(0xFF734D00)),
    done: StatusColor(Color(0xFFDDF5E3), Color(0xFF17602F)),
    working: StatusColor(Color(0xFFE0EBFF), Color(0xFF1F4FA8)),
    failed: StatusColor(Color(0xFFFFE2DE), Color(0xFFA1201A)),
  );

  final StatusColor waiting;
  final StatusColor done;
  final StatusColor working;
  final StatusColor failed;

  /// The colors of the theme around [context]; also works under a plain [ThemeData].
  static StatusColors of(BuildContext context) {
    final theme = Theme.of(context);
    return theme.extension<StatusColors>() ?? (theme.brightness == Brightness.dark ? dark : light);
  }

  @override
  StatusColors copyWith({StatusColor? waiting, StatusColor? done, StatusColor? working, StatusColor? failed}) =>
      StatusColors(
        waiting: waiting ?? this.waiting,
        done: done ?? this.done,
        working: working ?? this.working,
        failed: failed ?? this.failed,
      );

  @override
  StatusColors lerp(StatusColors? other, double t) => other == null
      ? this
      : StatusColors(
          waiting: StatusColor.lerp(waiting, other.waiting, t),
          done: StatusColor.lerp(done, other.done, t),
          working: StatusColor.lerp(working, other.working, t),
          failed: StatusColor.lerp(failed, other.failed, t),
        );
}
