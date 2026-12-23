import 'dart:math' as math;
import 'dart:ui' show lerpDouble;

import 'package:material_ui/material_ui.dart';

import '../theme/app_theme_spec.dart';
import 'ds_motion.dart';

/// Gently recedes background content (`scale: 1.0 -> 0.978`, `opacity: 1.0 -> 0.0`)
/// inside an isolated `RepaintBoundary` while an origin-expanded panel opens over it,
/// keeping the underlying watermark visible without foreground text bleed or relayouts.
class DsRecedeLayer extends StatelessWidget {
  const DsRecedeLayer({
    super.key,
    required this.animation,
    required this.ignoringPointers,
    required this.child,
  });

  final Animation<double> animation;
  final bool ignoringPointers;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    return IgnorePointer(
      ignoring: ignoringPointers,
      child: AnimatedBuilder(
        animation: animation,
        child: RepaintBoundary(child: child),
        builder: (context, cachedChild) {
          final t = animation.value.clamp(0.0, 1.0);
          if (t == 0.0) return cachedChild!;
          final opacity = (1.0 - t * 1.35).clamp(0.0, 1.0);
          final scale = 1.0 - (0.022 * t);
          return Opacity(
            opacity: opacity,
            child: Transform.scale(scale: scale, child: cachedChild),
          );
        },
      ),
    );
  }
}

/// Expands [child] organically from the screen coordinates of the first active
/// `GlobalKey` in [anchorKeys] into [targetInsets] within [stageKey], and folds
/// it back into that exact button on close.
///
/// Performance guarantee (Rule 1.2 — 60/120 FPS):
/// [child] is laid out ONCE at its final `targetRect.size` inside `OverflowBox`
/// + `RepaintBoundary`, so zero inner widget relayouts or text reflows occur
/// across animation frames.
class DsOriginExpandOverlay extends StatefulWidget {
  const DsOriginExpandOverlay({
    super.key,
    required this.open,
    required this.stageKey,
    required this.anchorKeys,
    required this.targetInsets,
    required this.controller,
    required this.child,
    this.originRadius = 11,
    this.targetRadius = 22,
  });

  final bool open;
  final GlobalKey stageKey;
  final List<GlobalKey> anchorKeys;
  final EdgeInsets targetInsets;
  final AnimationController controller;
  final Widget child;
  final double originRadius;
  final double targetRadius;

  @override
  State<DsOriginExpandOverlay> createState() => _DsOriginExpandOverlayState();
}

class _DsOriginExpandOverlayState extends State<DsOriginExpandOverlay> {
  Rect? _lastOriginRect;
  late final Animation<double> _curved = CurvedAnimation(
    parent: widget.controller,
    curve: DsMotion.organic,
    reverseCurve: DsMotion.settle,
  );

  @override
  void initState() {
    super.initState();
    if (widget.open) {
      widget.controller.value = 1.0;
    }
  }

  @override
  void didUpdateWidget(covariant DsOriginExpandOverlay oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.open != oldWidget.open) {
      _captureOriginRect();
      if (widget.open) {
        widget.controller.forward();
      } else {
        widget.controller.reverse();
      }
    }
  }

  Rect? _captureOriginRect() {
    final stageBox =
        widget.stageKey.currentContext?.findRenderObject() as RenderBox?;
    if (stageBox == null || !stageBox.hasSize) return _lastOriginRect;

    for (final key in widget.anchorKeys) {
      final box = key.currentContext?.findRenderObject() as RenderBox?;
      if (box != null && box.attached && box.hasSize) {
        final topLeft = box.localToGlobal(Offset.zero, ancestor: stageBox);
        if (topLeft.dx + box.size.width > 0 &&
            topLeft.dx < stageBox.size.width) {
          _lastOriginRect = topLeft & box.size;
          return _lastOriginRect;
        }
      }
    }
    return _lastOriginRect;
  }

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final surfaceAlpha = spec.highContrastBorder
        ? 0.96
        : (spec.watermarkAsset != null ? 0.56 : 0.78);

    return LayoutBuilder(
      builder: (context, constraints) {
        final stageSize = constraints.biggest;
        final targetRect = Rect.fromLTRB(
          widget.targetInsets.left,
          widget.targetInsets.top,
          math.max(
            widget.targetInsets.left + 320,
            stageSize.width - widget.targetInsets.right,
          ),
          math.max(
            widget.targetInsets.top + 240,
            stageSize.height - widget.targetInsets.bottom,
          ),
        );

        return AnimatedBuilder(
          animation: _curved,
          child: RepaintBoundary(child: widget.child),
          builder: (context, cachedPanel) {
            final t = _curved.value.clamp(0.0, 1.0);
            if (t == 0.0 && !widget.open) {
              return const SizedBox.shrink();
            }

            final originRect =
                _captureOriginRect() ??
                Rect.fromCenter(
                  center: targetRect.bottomLeft + const Offset(24, -24),
                  width: 38,
                  height: 38,
                );

            final currentRect = Rect.lerp(originRect, targetRect, t)!;
            final radius = lerpDouble(
              widget.originRadius,
              widget.targetRadius,
              t,
            )!;

            final alignX = targetRect.width > 0
                ? (((originRect.center.dx - targetRect.left) /
                                  targetRect.width) *
                              2 -
                          1)
                      .clamp(-1.0, 1.0)
                : -1.0;
            final alignY = targetRect.height > 0
                ? (((originRect.center.dy - targetRect.top) /
                                  targetRect.height) *
                              2 -
                          1)
                      .clamp(-1.0, 1.0)
                : 1.0;
            final originAlignment = Alignment(alignX, alignY);

            final contentOpacity = Curves.easeOut.transform(
              ((t - 0.14) / 0.86).clamp(0.0, 1.0),
            );
            final contentScale = lerpDouble(0.88, 1.0, t)!;
            final borderTone = Color.lerp(
              spec.accentColor.withValues(alpha: 0.75),
              spec.borderColor,
              t,
            )!;

            return Stack(
              fit: StackFit.expand,
              children: [
                Positioned.fromRect(
                  rect: currentRect,
                  child: IgnorePointer(
                    ignoring: !widget.open,
                    child: DecoratedBox(
                      decoration: BoxDecoration(
                        color: spec.surfaceColor.withValues(
                          alpha: surfaceAlpha,
                        ),
                        borderRadius: BorderRadius.circular(radius),
                        border: Border.all(
                          color: borderTone,
                          width: spec.borderWidth,
                        ),
                        boxShadow: spec.highContrastBorder
                            ? const []
                            : [
                                BoxShadow(
                                  color: Colors.black.withValues(
                                    alpha: (spec.isDark ? 0.28 : 0.08) * t,
                                  ),
                                  blurRadius: 22 * t,
                                  offset: Offset(0, 8 * t),
                                ),
                              ],
                      ),
                      child: ClipRRect(
                        borderRadius: BorderRadius.circular(
                          math.max(0, radius - spec.borderWidth),
                        ),
                        child: OverflowBox(
                          alignment: originAlignment,
                          minWidth: targetRect.width,
                          maxWidth: targetRect.width,
                          minHeight: targetRect.height,
                          maxHeight: targetRect.height,
                          child: Opacity(
                            opacity: contentOpacity,
                            child: Transform.scale(
                              scale: contentScale,
                              alignment: originAlignment,
                              child: cachedPanel,
                            ),
                          ),
                        ),
                      ),
                    ),
                  ),
                ),
              ],
            );
          },
        );
      },
    );
  }
}
