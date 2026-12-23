import 'dart:async';

import 'package:material_ui/material_ui.dart';

import '../motion/ds_motion.dart';
import '../theme/app_theme_spec.dart';

enum DsButtonVariant { primary, secondary, ghost, danger }

/// Custom tactile button with ZERO Material splash/ripple:
/// relies on clean hover tint and subtle micro-compression (scale 0.985).
class DsButton extends StatefulWidget {
  const DsButton({
    super.key,
    required this.label,
    required this.onPressed,
    this.icon,
    this.variant = DsButtonVariant.secondary,
    this.compact = false,
    this.loading = false,
    this.feedbackLabel,
  });

  final String label;
  final VoidCallback? onPressed;
  final IconData? icon;
  final DsButtonVariant variant;
  final bool compact;
  final bool loading;
  final String? feedbackLabel;

  @override
  State<DsButton> createState() => _DsButtonState();
}

class _DsButtonState extends State<DsButton> {
  bool _hovered = false;
  bool _pressed = false;
  bool _showingFeedback = false;
  Timer? _feedbackTimer;

  @override
  void dispose() {
    _feedbackTimer?.cancel();
    super.dispose();
  }

  void _handleTap() {
    final cb = widget.onPressed;
    if (cb == null || widget.loading) return;
    cb();
    if (widget.feedbackLabel != null) {
      _feedbackTimer?.cancel();
      setState(() => _showingFeedback = true);
      _feedbackTimer = Timer(const Duration(milliseconds: 1400), () {
        if (mounted) setState(() => _showingFeedback = false);
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final enabled = widget.onPressed != null && !widget.loading;

    Color bg;
    Color fg;
    Color border;
    switch (widget.variant) {
      case DsButtonVariant.primary:
        bg = spec.accentColor;
        fg = spec.onAccent;
        border = spec.accentColor;
      case DsButtonVariant.secondary:
        bg = spec.headerColor.withValues(alpha: _hovered ? 0.95 : 0.72);
        fg = spec.textColor;
        border = _hovered ? spec.accentColor.withValues(alpha: 0.6) : spec.borderColor;
      case DsButtonVariant.ghost:
        bg = _hovered
            ? spec.headerColor.withValues(alpha: 0.65)
            : Colors.transparent;
        fg = spec.textColor;
        border = Colors.transparent;
      case DsButtonVariant.danger:
        bg = spec.dangerColor.withValues(alpha: _hovered ? 0.22 : 0.13);
        fg = spec.dangerColor;
        border = spec.dangerColor.withValues(alpha: 0.45);
    }

    if (_showingFeedback) {
      bg = spec.successColor.withValues(alpha: 0.16);
      fg = spec.successColor;
      border = spec.successColor.withValues(alpha: 0.5);
    }

    final pad = widget.compact
        ? const EdgeInsets.symmetric(horizontal: 11, vertical: 7)
        : const EdgeInsets.symmetric(horizontal: 15, vertical: 10);

    return MouseRegion(
      cursor: enabled ? SystemMouseCursors.click : SystemMouseCursors.basic,
      onEnter: (_) => setState(() => _hovered = true),
      onExit: (_) => setState(() {
        _hovered = false;
        _pressed = false;
      }),
      child: GestureDetector(
        onTapDown: enabled ? (_) => setState(() => _pressed = true) : null,
        onTapUp: enabled ? (_) => setState(() => _pressed = false) : null,
        onTapCancel: () => setState(() => _pressed = false),
        onTap: enabled ? _handleTap : null,
        child: FocusableActionDetector(
          enabled: enabled,
          child: AnimatedScale(
            scale: _pressed ? 0.98 : 1.0,
            duration: DsMotion.micro,
            curve: DsMotion.organic,
            child: Opacity(
              opacity: enabled ? 1.0 : 0.45,
              child: AnimatedContainer(
                duration: DsMotion.micro,
                curve: DsMotion.organic,
                padding: pad,
                decoration: BoxDecoration(
                  color: bg,
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(color: border, width: spec.borderWidth),
                ),
                child: AnimatedSize(
                  duration: DsMotion.standard,
                  curve: DsMotion.organic,
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    mainAxisAlignment: MainAxisAlignment.center,
                    children: [
                      if (_showingFeedback) ...[
                        Icon(Icons.check_rounded, size: 16, color: fg),
                        const SizedBox(width: 6),
                      ] else if (widget.icon != null) ...[
                        Icon(
                          widget.icon,
                          size: widget.compact ? 15 : 17,
                          color: fg,
                        ),
                        const SizedBox(width: 7),
                      ],
                      Flexible(
                        child: Text(
                          _showingFeedback
                              ? widget.feedbackLabel!
                              : widget.label,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            color: fg,
                            fontSize: widget.compact ? 12.5 : 13.5,
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// Custom icon button with >=40px comfortable target and zero Material ripple.
class DsIconButton extends StatefulWidget {
  const DsIconButton({
    super.key,
    required this.icon,
    required this.onPressed,
    this.tooltip,
    this.active = false,
    this.size = 18,
    this.color,
  });

  final IconData icon;
  final VoidCallback? onPressed;
  final String? tooltip;
  final bool active;
  final double size;
  final Color? color;

  @override
  State<DsIconButton> createState() => _DsIconButtonState();
}

class _DsIconButtonState extends State<DsIconButton> {
  bool _hovered = false;
  bool _pressed = false;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final enabled = widget.onPressed != null;
    final fg = widget.color ??
        (widget.active
            ? spec.accentColor
            : (_hovered ? spec.textColor : spec.subtextColor));

    Widget btn = MouseRegion(
      cursor: enabled ? SystemMouseCursors.click : SystemMouseCursors.basic,
      onEnter: (_) => setState(() => _hovered = true),
      onExit: (_) => setState(() {
        _hovered = false;
        _pressed = false;
      }),
      child: GestureDetector(
        onTapDown: enabled ? (_) => setState(() => _pressed = true) : null,
        onTapUp: enabled ? (_) => setState(() => _pressed = false) : null,
        onTapCancel: () => setState(() => _pressed = false),
        onTap: widget.onPressed,
        child: AnimatedScale(
          scale: _pressed ? 0.92 : 1.0,
          duration: DsMotion.micro,
          child: AnimatedContainer(
            duration: DsMotion.micro,
            width: 38,
            height: 38,
            alignment: Alignment.center,
            decoration: BoxDecoration(
              color: widget.active
                  ? spec.accentColor.withValues(alpha: 0.14)
                  : (_hovered
                      ? spec.headerColor.withValues(alpha: 0.85)
                      : Colors.transparent),
              borderRadius: BorderRadius.circular(11),
              border: Border.all(
                color: widget.active
                    ? spec.accentColor.withValues(alpha: 0.45)
                    : Colors.transparent,
              ),
            ),
            child: Icon(widget.icon, size: widget.size, color: fg),
          ),
        ),
      ),
    );

    if (widget.tooltip != null && widget.tooltip!.isNotEmpty) {
      btn = Tooltip(message: widget.tooltip!, child: btn);
    }
    return btn;
  }
}

/// Inline destructive confirmation button (Rules 1.1 & 1.6):
/// First click swells/morphs in-place into [confirmLabel]; second click executes.
/// Zero intrusive "Are you sure?" popup dialog!
class DsInlineConfirmButton extends StatefulWidget {
  const DsInlineConfirmButton({
    super.key,
    required this.label,
    required this.confirmLabel,
    required this.onConfirmed,
    this.icon = Icons.delete_outline_rounded,
    this.timeout = const Duration(seconds: 4),
    this.compact = true,
  });

  final String label;
  final String confirmLabel;
  final VoidCallback onConfirmed;
  final IconData icon;
  final Duration timeout;
  final bool compact;

  @override
  State<DsInlineConfirmButton> createState() => _DsInlineConfirmButtonState();
}

class _DsInlineConfirmButtonState extends State<DsInlineConfirmButton> {
  bool _armed = false;
  Timer? _timer;

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  void _onTap() {
    if (!_armed) {
      setState(() => _armed = true);
      _timer?.cancel();
      _timer = Timer(widget.timeout, () {
        if (mounted) setState(() => _armed = false);
      });
      return;
    }
    _timer?.cancel();
    setState(() => _armed = false);
    widget.onConfirmed();
  }

  @override
  Widget build(BuildContext context) {
    return DsButton(
      label: _armed ? widget.confirmLabel : widget.label,
      icon: _armed ? Icons.warning_amber_rounded : widget.icon,
      variant: _armed ? DsButtonVariant.danger : DsButtonVariant.secondary,
      compact: widget.compact,
      onPressed: _onTap,
    );
  }
}
