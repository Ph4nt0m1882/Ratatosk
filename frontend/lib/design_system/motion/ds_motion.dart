import 'package:material_ui/material_ui.dart';

/// Organic motion tokens enforcing Rule 1.1 ("Nothing pops — inflate or slide from behind").
abstract final class DsMotion {
  static const Duration micro = Duration(milliseconds: 130);
  static const Duration standard = Duration(milliseconds: 220);
  static const Duration reveal = Duration(milliseconds: 260);

  static const Curve organic = Curves.easeOutCubic;
  static const Curve settle = Curves.easeInOutCubic;
}

/// Reveals [child] by unrolling/sliding it smoothly from behind its parent anchor
/// without ever teleporting or using `RenderFractionalTranslation` during dirty layout.
class DsSlideReveal extends StatefulWidget {
  const DsSlideReveal({
    super.key,
    required this.visible,
    required this.child,
    this.axis = Axis.vertical,
    this.fromTop = false,
    this.duration = DsMotion.reveal,
  });

  final bool visible;
  final Widget child;
  final Axis axis;
  final bool fromTop;
  final Duration duration;

  @override
  State<DsSlideReveal> createState() => _DsSlideRevealState();
}

class _DsSlideRevealState extends State<DsSlideReveal>
    with SingleTickerProviderStateMixin {
  late final AnimationController _controller = AnimationController(
    vsync: this,
    duration: widget.duration,
    value: widget.visible ? 1.0 : 0.0,
  );
  late Animation<double> _curved = CurvedAnimation(
    parent: _controller,
    curve: DsMotion.organic,
    reverseCurve: DsMotion.settle,
  );

  @override
  void didUpdateWidget(covariant DsSlideReveal oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.duration != widget.duration) {
      _controller.duration = widget.duration;
      _curved = CurvedAnimation(
        parent: _controller,
        curve: DsMotion.organic,
        reverseCurve: DsMotion.settle,
      );
    }
    if (widget.visible != oldWidget.visible) {
      if (widget.visible) {
        _controller.forward();
      } else {
        _controller.reverse();
      }
    }
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return AnimatedBuilder(
      animation: _curved,
      child: widget.child,
      builder: (context, child) {
        final t = _curved.value.clamp(0.0, 1.0);
        if (t == 0.0 && !widget.visible) {
          return const SizedBox.shrink();
        }
        final alignment = widget.axis == Axis.vertical
            ? (widget.fromTop ? Alignment.bottomCenter : Alignment.topCenter)
            : (widget.fromTop ? Alignment.centerRight : Alignment.centerLeft);

        return IgnorePointer(
          ignoring: !widget.visible,
          child: ClipRect(
            child: Align(
              alignment: alignment,
              heightFactor: widget.axis == Axis.vertical ? t : null,
              widthFactor: widget.axis == Axis.horizontal ? t : null,
              child: Opacity(opacity: t, child: child),
            ),
          ),
        );
      },
    );
  }
}

/// In-place morphing pill (inspired by YouTube's inline "+5s" scrubber swell):
/// expands smoothly in place to show transient feedback instead of a floating toast.
class DsMorphPill extends StatelessWidget {
  const DsMorphPill({
    super.key,
    required this.expanded,
    required this.idleChild,
    required this.activeChild,
    required this.backgroundColor,
    required this.borderColor,
    this.borderRadius = 999,
    this.padding = const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
  });

  final bool expanded;
  final Widget idleChild;
  final Widget activeChild;
  final Color backgroundColor;
  final Color borderColor;
  final double borderRadius;
  final EdgeInsets padding;

  @override
  Widget build(BuildContext context) {
    return RepaintBoundary(
      child: AnimatedContainer(
        duration: DsMotion.standard,
        curve: DsMotion.organic,
        padding: padding,
        decoration: BoxDecoration(
          color: backgroundColor,
          borderRadius: BorderRadius.circular(borderRadius),
          border: Border.all(color: borderColor),
        ),
        child: AnimatedSize(
          duration: DsMotion.standard,
          curve: DsMotion.organic,
          child: expanded ? activeChild : idleChild,
        ),
      ),
    );
  }
}
