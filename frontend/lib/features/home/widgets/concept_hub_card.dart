import 'package:material_ui/material_ui.dart';

import '../../../design_system/design_system.dart';
import 'book_emblem.dart';
import 'brush_emblem.dart';
import 'gamepad_emblem.dart';
import 'globe_emblem.dart';

/// Identifies which procedural 120fps vector emblem animation a universe card uses.
enum UniverseEmblemKind { icon, gamepad, globe, book, brush }

/// Descriptor for one of the 4 integrated Ratatosk universe concepts on the home screen.
class UniverseConceptSpec {
  const UniverseConceptSpec({
    required this.id,
    required this.icon,
    required this.accentColor,
    required this.title,
    required this.subtitle,
    this.vectorAsset,
    this.emblemKind = UniverseEmblemKind.icon,
    this.emblemKey,
  });

  final String id;
  final IconData icon;
  final Color accentColor;
  final String title;
  final String subtitle;
  final String? vectorAsset;
  final UniverseEmblemKind emblemKind;
  final GlobalKey? emblemKey;
}

class ConceptHubCard extends StatefulWidget {
  const ConceptHubCard({
    super.key,
    required this.concept,
    required this.splitTooltip,
    required this.onTap,
    required this.onSplit,
    this.onPortalDiveReady,
    this.hideEmblem = false,
  });

  final UniverseConceptSpec concept;
  final String splitTooltip;
  final VoidCallback onTap;
  final VoidCallback onSplit;
  final VoidCallback? onPortalDiveReady;
  final bool hideEmblem;

  @override
  State<ConceptHubCard> createState() => _ConceptHubCardState();
}

class _ConceptHubCardState extends State<ConceptHubCard> {
  bool _hovered = false;
  bool _pressed = false;
  bool _playingSelect = false;

  @override
  void initState() {
    super.initState();
    _prewarmVector();
  }

  @override
  void didUpdateWidget(covariant ConceptHubCard oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.concept.vectorAsset != widget.concept.vectorAsset) {
      _prewarmVector();
    }
  }

  void _prewarmVector() {
    final path = widget.concept.vectorAsset;
    if (path != null) {
      DsVectorAnimData.loadFromAsset(path);
    }
  }

  void _handleCardTap() {
    final c = widget.concept;
    if (_playingSelect) {
      // Optional 2nd-click shortcut: snap emblem and trigger portal dive immediately!
      setState(() => _playingSelect = false);
      if (widget.onPortalDiveReady != null) {
        widget.onPortalDiveReady!();
      } else {
        widget.onTap();
      }
      return;
    }

    if ((c.emblemKind == UniverseEmblemKind.gamepad && c.vectorAsset != null) ||
        c.emblemKind == UniverseEmblemKind.globe ||
        c.emblemKind == UniverseEmblemKind.book ||
        c.emblemKind == UniverseEmblemKind.brush) {
      if (widget.onPortalDiveReady != null) {
        setState(() => _playingSelect = true);
        return;
      }
    }

    widget.onTap();
  }

  void _onSelectAnimCompleted() {
    if (!mounted) return;
    setState(() => _playingSelect = false);
    if (widget.onPortalDiveReady != null) {
      widget.onPortalDiveReady!();
    } else {
      widget.onTap();
    }
  }

  Widget _buildEmblem(AppThemeSpec spec) {
    final c = widget.concept;
    if (c.emblemKind == UniverseEmblemKind.gamepad && c.vectorAsset != null) {
      return SizedBox(
        key: c.emblemKey,
        width: 54,
        height: 54,
        child: Opacity(
          opacity: widget.hideEmblem ? 0.0 : 1.0,
          child: GamepadEmblem(
            assetPath: c.vectorAsset!,
            size: 54,
            accentColor: c.accentColor,
            hovered: _hovered,
            groundPounding: _playingSelect,
            onGroundPoundFinished: _onSelectAnimCompleted,
          ),
        ),
      );
    }

    if (c.emblemKind == UniverseEmblemKind.globe) {
      return SizedBox(
        key: c.emblemKey,
        width: 54,
        height: 54,
        child: Opacity(
          opacity: widget.hideEmblem ? 0.0 : 1.0,
          child: GlobeEmblem(
            size: 54,
            accentColor: c.accentColor,
            hovered: _hovered,
            diving: _playingSelect,
            onDiveReady: _onSelectAnimCompleted,
          ),
        ),
      );
    }

    if (c.emblemKind == UniverseEmblemKind.book) {
      return SizedBox(
        key: c.emblemKey,
        width: 54,
        height: 54,
        child: Opacity(
          opacity: widget.hideEmblem ? 0.0 : 1.0,
          child: BookEmblem(
            size: 54,
            accentColor: c.accentColor,
            hovered: _hovered,
            flippingToDive: _playingSelect,
            onDiveReady: _onSelectAnimCompleted,
          ),
        ),
      );
    }

    if (c.emblemKind == UniverseEmblemKind.brush) {
      return SizedBox(
        key: c.emblemKey,
        width: 54,
        height: 54,
        child: Opacity(
          opacity: widget.hideEmblem ? 0.0 : 1.0,
          child: BrushEmblem(
            size: 54,
            accentColor: c.accentColor,
            hovered: _hovered,
            paintingToReveal: _playingSelect,
            onPaintReady: _onSelectAnimCompleted,
          ),
        ),
      );
    }

    return Container(
      key: c.emblemKey,
      width: 48,
      height: 48,
      alignment: Alignment.center,
      decoration: BoxDecoration(
        color: c.accentColor.withValues(alpha: 0.15),
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: c.accentColor.withValues(alpha: 0.35)),
      ),
      child: Icon(c.icon, color: c.accentColor, size: 22),
    );
  }

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final c = widget.concept;

    final idleAlpha = spec.highContrastBorder
        ? 0.95
        : (spec.watermarkAsset != null ? 0.50 : 0.72);
    final hoverAlpha = spec.highContrastBorder
        ? 0.98
        : (spec.watermarkAsset != null ? 0.66 : 0.84);

    return MouseRegion(
      cursor: SystemMouseCursors.click,
      onEnter: (_) => setState(() => _hovered = true),
      onExit: (_) => setState(() {
        _hovered = false;
        _pressed = false;
      }),
      child: GestureDetector(
        onTapDown: (_) => setState(() => _pressed = true),
        onTapUp: (_) => setState(() => _pressed = false),
        onTapCancel: () => setState(() => _pressed = false),
        onTap: _handleCardTap,
        child: AnimatedScale(
          scale: _pressed ? 0.985 : (_hovered ? 1.012 : 1.0),
          duration: DsMotion.micro,
          curve: DsMotion.organic,
          child: AnimatedContainer(
            duration: DsMotion.micro,
            curve: DsMotion.organic,
            padding: const EdgeInsets.all(18),
            decoration: BoxDecoration(
              color: spec.surfaceColor.withValues(
                alpha: _hovered ? hoverAlpha : idleAlpha,
              ),
              borderRadius: BorderRadius.circular(20),
              border: Border.all(
                color: (_hovered || _playingSelect)
                    ? c.accentColor.withValues(alpha: 0.75)
                    : spec.borderColor,
                width: (_hovered || _playingSelect) ? 1.4 : spec.borderWidth,
              ),
              boxShadow: spec.highContrastBorder
                  ? const []
                  : [
                      BoxShadow(
                        color: (_hovered || _playingSelect)
                            ? c.accentColor.withValues(alpha: 0.16)
                            : Colors.black.withValues(
                                alpha: spec.isDark ? 0.18 : 0.05,
                              ),
                        blurRadius: (_hovered || _playingSelect) ? 18 : 10,
                        offset: const Offset(0, 5),
                      ),
                    ],
            ),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.center,
              children: [
                _buildEmblem(spec),
                const SizedBox(width: 14),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Row(
                        children: [
                          Expanded(
                            child: Text(
                              c.title,
                              style: TextStyle(
                                color: spec.textColor,
                                fontSize: 15,
                                fontWeight: FontWeight.w700,
                              ),
                            ),
                          ),
                          AnimatedOpacity(
                            duration: DsMotion.micro,
                            opacity: _hovered ? 1.0 : 0.0,
                            child: Tooltip(
                              message: widget.splitTooltip,
                              child: GestureDetector(
                                onTap: widget.onSplit,
                                child: Padding(
                                  padding: const EdgeInsets.all(2),
                                  child: Icon(
                                    Icons.vertical_split_rounded,
                                    size: 16,
                                    color: spec.subtextColor,
                                  ),
                                ),
                              ),
                            ),
                          ),
                        ],
                      ),
                      const SizedBox(height: 4),
                      Text(
                        c.subtitle,
                        style: TextStyle(
                          color: spec.subtextColor,
                          fontSize: 12.5,
                          height: 1.38,
                        ),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
