import 'dart:async';

import 'package:flutter_svg/flutter_svg.dart';
import 'package:material_ui/material_ui.dart';

import '../../design_system/design_system.dart';
import '../../widgets/animated_ratatosk.dart';

/// Brand mark rendering `ratatosk.svg` in its original low-poly colors,
/// awakening into a full skeletal gallop (`AnimatedRatatosk`) upon 3 rapid clicks!
class RatatoskBrandMark extends StatefulWidget {
  const RatatoskBrandMark({
    super.key,
    this.size = 24,
    this.originalColors = true,
    this.framed = true,
    this.runDuration = const Duration(milliseconds: 4200),
    this.onSecretUnlocked,
  });

  final double size;
  final bool originalColors;
  final bool framed;
  final Duration runDuration;
  final VoidCallback? onSecretUnlocked;

  @override
  State<RatatoskBrandMark> createState() => _RatatoskBrandMarkState();
}

class _RatatoskBrandMarkState extends State<RatatoskBrandMark> {
  static const Duration _rapidTapWindow = Duration(milliseconds: 480);

  int _rapidTapCount = 0;
  DateTime? _lastTapAt;
  bool _running = false;
  bool _everAwakened = false;
  Timer? _stopRunTimer;

  @override
  void initState() {
    super.initState();
    // Pre-warm the polygon mesh once so triple-click awakens Ratatosk on frame 0 without blink.
    RatatoskMesh.loadFromAsset('assets/brandings/ratatosk.svg');
  }

  @override
  void dispose() {
    _stopRunTimer?.cancel();
    super.dispose();
  }

  void _onTap() {
    final now = DateTime.now();
    if (_lastTapAt != null && now.difference(_lastTapAt!) <= _rapidTapWindow) {
      _rapidTapCount++;
    } else {
      _rapidTapCount = 1;
    }
    _lastTapAt = now;

    if (_rapidTapCount >= 3) {
      _rapidTapCount = 0;
      _lastTapAt = null;
      _triggerGallop();
    }
  }

  void _triggerGallop() {
    _stopRunTimer?.cancel();
    if (_running) {
      // Triple-clicking again while running lets him coast back to rest early
      setState(() => _running = false);
      return;
    }
    setState(() {
      _everAwakened = true;
      _running = true;
    });
    widget.onSecretUnlocked?.call();
    _stopRunTimer = Timer(widget.runDuration, () {
      if (mounted) setState(() => _running = false);
    });
  }

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;

    final Widget artwork = (widget.originalColors && _everAwakened)
        ? AnimatedRatatosk(
            assetPath: 'assets/brandings/ratatosk.svg',
            size: widget.size,
            running: _running,
            startFromRest: true,
            showShadow: widget.size >= 36,
          )
        : SvgPicture.asset(
            'assets/brandings/ratatosk.svg',
            width: widget.size,
            height: widget.size,
            colorFilter: widget.originalColors
                ? null
                : ColorFilter.mode(spec.accentColor, BlendMode.srcIn),
            placeholderBuilder: (_) => Icon(
              Icons.forest_rounded,
              size: widget.size * 0.85,
              color: spec.accentColor,
            ),
          );

    if (!widget.framed) {
      return MouseRegion(
        cursor: SystemMouseCursors.click,
        child: GestureDetector(
          behavior: HitTestBehavior.opaque,
          onTap: _onTap,
          child: SizedBox(
            width: widget.size,
            height: widget.size,
            child: Center(child: artwork),
          ),
        ),
      );
    }

    return MouseRegion(
      cursor: SystemMouseCursors.click,
      child: GestureDetector(
        onTap: _onTap,
        child: Container(
          width: widget.size + 12,
          height: widget.size + 12,
          alignment: Alignment.center,
          decoration: BoxDecoration(
            color: spec.surfaceColor.withValues(alpha: 0.45),
            borderRadius: BorderRadius.circular(12),
            border: Border.all(color: spec.borderColor),
          ),
          child: artwork,
        ),
      ),
    );
  }
}
