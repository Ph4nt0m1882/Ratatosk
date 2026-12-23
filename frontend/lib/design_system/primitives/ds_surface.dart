import 'package:material_ui/material_ui.dart';

import '../motion/ds_motion.dart';
import '../theme/app_theme_spec.dart';

/// Signature "floating framed island" container (Level 3.2):
/// detached surface with crisp 1px border, generous radius, and light translucency.
class DsSurface extends StatelessWidget {
  const DsSurface({
    super.key,
    required this.child,
    this.padding = const EdgeInsets.all(16),
    this.radius = 22,
    this.elevated = true,
    this.useHeaderFill = false,
    this.opacity,
    this.borderColor,
  });

  final Widget child;
  final EdgeInsetsGeometry padding;
  final double radius;
  final bool elevated;
  final bool useHeaderFill;
  final double? opacity;
  final Color? borderColor;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final resolvedOpacity =
        opacity ??
        (spec.highContrastBorder
            ? 0.96
            : (spec.watermarkAsset != null ? 0.56 : 0.76));
    final fill = (useHeaderFill ? spec.headerColor : spec.surfaceColor)
        .withValues(alpha: resolvedOpacity);

    return AnimatedContainer(
      duration: DsMotion.standard,
      curve: DsMotion.organic,
      padding: padding,
      decoration: BoxDecoration(
        color: fill,
        borderRadius: BorderRadius.circular(radius),
        border: Border.all(
          color: borderColor ?? spec.borderColor,
          width: spec.borderWidth,
        ),
        boxShadow: elevated && !spec.highContrastBorder
            ? [
                BoxShadow(
                  color: Colors.black.withValues(alpha: spec.isDark ? 0.24 : 0.06),
                  blurRadius: 18,
                  offset: const Offset(0, 6),
                ),
              ]
            : const [],
      ),
      child: child,
    );
  }
}

/// Accessible status pill pairing an icon AND text (never color-only, Rule 1.10).
class DsStatusPill extends StatelessWidget {
  const DsStatusPill({
    super.key,
    required this.label,
    required this.icon,
    this.color,
    this.tabular = false,
  });

  final String label;
  final IconData icon;
  final Color? color;
  final bool tabular;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final tone = color ?? spec.accentColor;
    final baseStyle = TextStyle(
      color: tone,
      fontSize: 12,
      fontWeight: FontWeight.w600,
    );
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
      decoration: BoxDecoration(
        color: tone.withValues(alpha: 0.12),
        borderRadius: BorderRadius.circular(999),
        border: Border.all(
          color: tone.withValues(alpha: spec.highContrastBorder ? 0.9 : 0.32),
          width: spec.highContrastBorder ? 1.5 : 1.0,
        ),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(icon, size: 14, color: tone),
          const SizedBox(width: 6),
          Text(label, style: tabular ? spec.tabular(baseStyle) : baseStyle),
        ],
      ),
    );
  }
}

/// Clean section title row with optional trailing widget (e.g. InfoTip or action).
class DsSectionHeader extends StatelessWidget {
  const DsSectionHeader({
    super.key,
    required this.title,
    this.subtitle,
    this.trailing,
  });

  final String title;
  final String? subtitle;
  final Widget? trailing;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    return Row(
      crossAxisAlignment: CrossAxisAlignment.center,
      children: [
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                title,
                style: TextStyle(
                  color: spec.textColor,
                  fontSize: 15,
                  fontWeight: FontWeight.w700,
                ),
              ),
              if (subtitle != null) ...[
                const SizedBox(height: 2),
                Text(
                  subtitle!,
                  style: TextStyle(
                    color: spec.subtextColor,
                    fontSize: 12.5,
                  ),
                ),
              ],
            ],
          ),
        ),
        ?trailing,
      ],
    );
  }
}
