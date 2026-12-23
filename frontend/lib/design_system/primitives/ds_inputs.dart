import 'package:material_ui/material_ui.dart';

import '../motion/ds_motion.dart';
import '../theme/app_theme_spec.dart';
import 'ds_button.dart';

/// Custom crisp toggle switch replacing the chunky default Material 3 switch.
class DsSwitch extends StatelessWidget {
  const DsSwitch({
    super.key,
    required this.value,
    required this.onChanged,
    this.label,
  });

  final bool value;
  final ValueChanged<bool>? onChanged;
  final String? label;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final enabled = onChanged != null;
    final track = AnimatedContainer(
      duration: DsMotion.micro,
      curve: DsMotion.organic,
      width: 42,
      height: 24,
      padding: const EdgeInsets.all(3),
      decoration: BoxDecoration(
        color: value
            ? spec.accentColor
            : spec.headerColor.withValues(alpha: 0.9),
        borderRadius: BorderRadius.circular(999),
        border: Border.all(
          color: value ? spec.accentColor : spec.borderColor,
          width: spec.borderWidth,
        ),
      ),
      child: AnimatedAlign(
        duration: DsMotion.micro,
        curve: DsMotion.organic,
        alignment: value ? Alignment.centerRight : Alignment.centerLeft,
        child: Container(
          width: 16,
          height: 16,
          decoration: BoxDecoration(
            color: value ? spec.onAccent : spec.subtextColor,
            shape: BoxShape.circle,
          ),
        ),
      ),
    );
    return MouseRegion(
      cursor: enabled ? SystemMouseCursors.click : SystemMouseCursors.basic,
      child: GestureDetector(
        onTap: enabled ? () => onChanged!(!value) : null,
        child: Opacity(
          opacity: enabled ? 1.0 : 0.45,
          child: label == null
              ? track
              : Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    track,
                    const SizedBox(width: 8),
                    Flexible(
                      child: Text(
                        label!,
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          color: spec.textColor,
                          fontSize: 12.5,
                          fontWeight: FontWeight.w500,
                        ),
                      ),
                    ),
                  ],
                ),
        ),
      ),
    );
  }
}

/// Clean custom text field with crisp border and zero Material clutter.
class DsTextField extends StatelessWidget {
  const DsTextField({
    super.key,
    this.controller,
    this.label,
    this.hint,
    this.obscureText = false,
    this.maxLines = 1,
    this.onChanged,
    this.onSubmitted,
    this.prefixIcon,
    this.suffix,
    this.autofocus = false,
    this.focusNode,
  });

  final TextEditingController? controller;
  final String? label;
  final String? hint;
  final bool obscureText;
  final int? maxLines;
  final ValueChanged<String>? onChanged;
  final ValueChanged<String>? onSubmitted;
  final IconData? prefixIcon;
  final Widget? suffix;
  final bool autofocus;
  final FocusNode? focusNode;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: [
        if (label != null) ...[
          Text(
            label!,
            style: TextStyle(
              color: spec.subtextColor,
              fontSize: 12,
              fontWeight: FontWeight.w600,
            ),
          ),
          const SizedBox(height: 6),
        ],
        TextField(
          controller: controller,
          focusNode: focusNode,
          autofocus: autofocus,
          obscureText: obscureText,
          maxLines: obscureText ? 1 : maxLines,
          onChanged: onChanged,
          onSubmitted: onSubmitted,
          style: TextStyle(color: spec.textColor, fontSize: 13.5),
          decoration: InputDecoration(
            hintText: hint,
            hintStyle: TextStyle(color: spec.subtextColor.withValues(alpha: 0.75)),
            filled: true,
            fillColor: spec.headerColor.withValues(alpha: 0.55),
            isDense: true,
            contentPadding: const EdgeInsets.symmetric(horizontal: 13, vertical: 11),
            prefixIcon: prefixIcon != null
                ? Icon(prefixIcon, size: 17, color: spec.subtextColor)
                : null,
            suffixIcon: suffix,
            border: OutlineInputBorder(
              borderRadius: BorderRadius.circular(12),
              borderSide: BorderSide(color: spec.borderColor, width: spec.borderWidth),
            ),
            enabledBorder: OutlineInputBorder(
              borderRadius: BorderRadius.circular(12),
              borderSide: BorderSide(color: spec.borderColor, width: spec.borderWidth),
            ),
            focusedBorder: OutlineInputBorder(
              borderRadius: BorderRadius.circular(12),
              borderSide: BorderSide(color: spec.accentColor, width: 1.6),
            ),
          ),
        ),
      ],
    );
  }
}

/// Sliding pill tab bar (replaces default Material TabBar).
class DsSegmentedBar<T> extends StatelessWidget {
  const DsSegmentedBar({
    super.key,
    required this.items,
    required this.selected,
    required this.onChanged,
  });

  final List<({T value, String label, IconData? icon})> items;
  final T selected;
  final ValueChanged<T> onChanged;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    return Container(
      padding: const EdgeInsets.all(4),
      decoration: BoxDecoration(
        color: spec.headerColor.withValues(alpha: 0.75),
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: spec.borderColor, width: spec.borderWidth),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: items.map((item) {
          final isSel = item.value == selected;
          return GestureDetector(
            onTap: () => onChanged(item.value),
            child: MouseRegion(
              cursor: SystemMouseCursors.click,
              child: AnimatedContainer(
                duration: DsMotion.micro,
                curve: DsMotion.organic,
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 7),
                decoration: BoxDecoration(
                  color: isSel ? spec.surfaceColor : Colors.transparent,
                  borderRadius: BorderRadius.circular(10),
                  border: Border.all(
                    color: isSel
                        ? spec.accentColor.withValues(alpha: 0.45)
                        : Colors.transparent,
                  ),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    if (item.icon != null) ...[
                      Icon(
                        item.icon,
                        size: 15,
                        color: isSel ? spec.accentColor : spec.subtextColor,
                      ),
                      const SizedBox(width: 6),
                    ],
                    Text(
                      item.label,
                      style: TextStyle(
                        color: isSel ? spec.textColor : spec.subtextColor,
                        fontSize: 12.5,
                        fontWeight: isSel ? FontWeight.w700 : FontWeight.w500,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          );
        }).toList(),
      ),
    );
  }
}

/// Lightweight 60fps minimalist loader (replaces generic CircularProgressIndicator).
class DsLoader extends StatefulWidget {
  const DsLoader({super.key, this.size = 18, this.label});

  final double size;
  final String? label;

  @override
  State<DsLoader> createState() => _DsLoaderState();
}

class _DsLoaderState extends State<DsLoader> with SingleTickerProviderStateMixin {
  late final AnimationController _ctrl;

  @override
  void initState() {
    super.initState();
    _ctrl = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 900),
    )..repeat();
  }

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final spinner = RepaintBoundary(
      child: SizedBox(
        width: widget.size,
        height: widget.size,
        child: AnimatedBuilder(
          animation: _ctrl,
          builder: (_, _) => CustomPaint(
            painter: _ArcLoaderPainter(
              progress: _ctrl.value,
              color: spec.accentColor,
              trackColor: spec.borderColor,
            ),
          ),
        ),
      ),
    );
    if (widget.label == null) return spinner;
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        spinner,
        const SizedBox(width: 10),
        Text(
          widget.label!,
          style: TextStyle(color: spec.subtextColor, fontSize: 13),
        ),
      ],
    );
  }
}

class _ArcLoaderPainter extends CustomPainter {
  const _ArcLoaderPainter({
    required this.progress,
    required this.color,
    required this.trackColor,
  });

  final double progress;
  final Color color;
  final Color trackColor;

  @override
  void paint(Canvas canvas, Size size) {
    final rect = Offset.zero & size;
    final stroke = (size.width * 0.13).clamp(2.0, 3.2);
    canvas.drawArc(
      rect.deflate(stroke / 2),
      0,
      6.283185,
      false,
      Paint()
        ..color = trackColor
        ..style = PaintingStyle.stroke
        ..strokeWidth = stroke,
    );
    canvas.drawArc(
      rect.deflate(stroke / 2),
      progress * 6.283185,
      2.1,
      false,
      Paint()
        ..color = color
        ..style = PaintingStyle.stroke
        ..strokeCap = StrokeCap.round
        ..strokeWidth = stroke,
    );
  }

  @override
  bool shouldRepaint(_ArcLoaderPainter oldDelegate) =>
      oldDelegate.progress != progress || oldDelegate.color != color;
}

/// Standardized 4-state view (Rule 1.9): loading / error+retry / empty / data.
class DsAsyncView extends StatelessWidget {
  const DsAsyncView({
    super.key,
    required this.loading,
    required this.isEmpty,
    required this.emptyTitle,
    required this.child,
    this.error,
    this.emptySubtitle,
    this.emptyActionLabel,
    this.onEmptyAction,
    this.retryLabel = 'Retry',
    this.onRetry,
  });

  final bool loading;
  final String? error;
  final bool isEmpty;
  final String emptyTitle;
  final String? emptySubtitle;
  final String? emptyActionLabel;
  final VoidCallback? onEmptyAction;
  final String retryLabel;
  final VoidCallback? onRetry;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    if (loading) {
      return const Center(child: DsLoader(size: 26));
    }
    if (error != null && error!.isNotEmpty) {
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(Icons.error_outline_rounded, color: spec.dangerColor, size: 30),
              const SizedBox(height: 10),
              Text(
                error!,
                textAlign: TextAlign.center,
                style: TextStyle(color: spec.textColor, fontSize: 13.5),
              ),
              if (onRetry != null) ...[
                const SizedBox(height: 14),
                DsButton(
                  label: retryLabel,
                  icon: Icons.refresh_rounded,
                  onPressed: onRetry,
                ),
              ],
            ],
          ),
        ),
      );
    }
    if (isEmpty) {
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(
                emptyTitle,
                style: TextStyle(
                  color: spec.textColor,
                  fontSize: 15,
                  fontWeight: FontWeight.w700,
                ),
              ),
              if (emptySubtitle != null) ...[
                const SizedBox(height: 6),
                Text(
                  emptySubtitle!,
                  textAlign: TextAlign.center,
                  style: TextStyle(color: spec.subtextColor, fontSize: 13),
                ),
              ],
              if (emptyActionLabel != null && onEmptyAction != null) ...[
                const SizedBox(height: 14),
                DsButton(
                  label: emptyActionLabel!,
                  variant: DsButtonVariant.primary,
                  onPressed: onEmptyAction,
                ),
              ],
            ],
          ),
        ),
      );
    }
    return child;
  }
}
