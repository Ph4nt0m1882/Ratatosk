import 'package:material_ui/material_ui.dart';

import '../motion/ds_motion.dart';
import '../primitives/ds_button.dart';
import '../primitives/ds_surface.dart';
import '../theme/app_theme_spec.dart';

/// Pedagogical step-by-step explainer (Rules 1.5 & 3.4: "Automated or Explained").
/// Slides smoothly out from behind its trigger instead of popping a modal.
class DsInfoTip extends StatefulWidget {
  const DsInfoTip({
    super.key,
    required this.title,
    required this.summary,
    this.steps = const [],
    this.actionLabel,
    this.onAction,
    this.triggerLabel,
  });

  final String title;
  final String summary;
  final List<String> steps;
  final String? actionLabel;
  final VoidCallback? onAction;
  final String? triggerLabel;

  @override
  State<DsInfoTip> createState() => _DsInfoTipState();
}

class _DsInfoTipState extends State<DsInfoTip> {
  bool _open = false;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: [
        DsButton(
          label: widget.triggerLabel ?? widget.title,
          icon: _open ? Icons.help_rounded : Icons.help_outline_rounded,
          variant: DsButtonVariant.ghost,
          compact: true,
          onPressed: () => setState(() => _open = !_open),
        ),
        DsSlideReveal(
          visible: _open,
          fromTop: true,
          child: Padding(
            padding: const EdgeInsets.only(top: 8),
            child: DsSurface(
              useHeaderFill: true,
              elevated: false,
              radius: 16,
              padding: const EdgeInsets.all(14),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    widget.title,
                    style: TextStyle(
                      color: spec.textColor,
                      fontSize: 13.5,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  const SizedBox(height: 6),
                  Text(
                    widget.summary,
                    style: TextStyle(
                      color: spec.subtextColor,
                      fontSize: 12.5,
                      height: 1.45,
                    ),
                  ),
                  if (widget.steps.isNotEmpty) ...[
                    const SizedBox(height: 10),
                    for (var i = 0; i < widget.steps.length; i++)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 6),
                        child: Row(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Container(
                              width: 20,
                              height: 20,
                              alignment: Alignment.center,
                              decoration: BoxDecoration(
                                color: spec.accentColor.withValues(alpha: 0.14),
                                shape: BoxShape.circle,
                              ),
                              child: Text(
                                '${i + 1}',
                                style: spec.tabular(
                                  TextStyle(
                                    color: spec.accentColor,
                                    fontSize: 11,
                                    fontWeight: FontWeight.w700,
                                  ),
                                ),
                              ),
                            ),
                            const SizedBox(width: 8),
                            Expanded(
                              child: Text(
                                widget.steps[i],
                                style: TextStyle(
                                  color: spec.textColor,
                                  fontSize: 12.5,
                                  height: 1.4,
                                ),
                              ),
                            ),
                          ],
                        ),
                      ),
                  ],
                  if (widget.actionLabel != null && widget.onAction != null) ...[
                    const SizedBox(height: 8),
                    DsButton(
                      label: widget.actionLabel!,
                      icon: Icons.arrow_forward_rounded,
                      variant: DsButtonVariant.secondary,
                      compact: true,
                      onPressed: widget.onAction,
                    ),
                  ],
                ],
              ),
            ),
          ),
        ),
      ],
    );
  }
}
