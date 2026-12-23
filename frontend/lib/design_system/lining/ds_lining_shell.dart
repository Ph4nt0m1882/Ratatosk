import 'package:material_ui/material_ui.dart';

import '../motion/ds_motion.dart';
import '../theme/app_theme_spec.dart';

/// Signature "Doublure dépliable" (*Lining*, Level 3.2):
/// Wraps [core] inside a soft outer shell that expands smoothly to reveal
/// contextual headers/panels from behind the core without ever popping dialogs.
class DsLiningShell extends StatelessWidget {
  const DsLiningShell({
    super.key,
    required this.active,
    required this.core,
    this.topLining,
    this.bottomLining,
    this.focused = false,
    this.coreRadius = 22,
  });

  final bool active;
  final Widget core;
  final Widget? topLining;
  final Widget? bottomLining;
  final bool focused;
  final double coreRadius;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    return RepaintBoundary(
      child: AnimatedContainer(
        duration: DsMotion.standard,
        curve: DsMotion.organic,
        padding: active ? const EdgeInsets.all(6) : EdgeInsets.zero,
        decoration: BoxDecoration(
          color: active
              ? spec.headerColor.withValues(alpha: 0.88)
              : Colors.transparent,
          borderRadius: BorderRadius.circular(active ? coreRadius + 6 : coreRadius),
          border: active
              ? Border.all(
                  color: focused
                      ? spec.accentColor.withValues(alpha: 0.6)
                      : spec.borderColor,
                  width: spec.borderWidth,
                )
              : null,
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (topLining != null)
              DsSlideReveal(
                visible: active,
                fromTop: false,
                child: Padding(
                  padding: const EdgeInsets.only(bottom: 6),
                  child: topLining!,
                ),
              ),
            core,
            if (bottomLining != null)
              DsSlideReveal(
                visible: active,
                fromTop: true,
                child: Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: bottomLining!,
                ),
              ),
          ],
        ),
      ),
    );
  }
}
