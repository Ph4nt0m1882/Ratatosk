import 'package:material_ui/material_ui.dart';

import '../../../app/widgets/ratatosk_brand_mark.dart';
import '../../../core/l10n/locale_controller.dart';
import '../../../design_system/design_system.dart';
import '../widgets/concept_hub_card.dart';

export '../widgets/concept_hub_card.dart'
    show UniverseConceptSpec, UniverseEmblemKind;

/// Calm, breathing Home view:
/// Medallion + warm greeting + 4 integrated Universe Concept cards (2x2) + clean composer bar.
class WelcomeHubView extends StatefulWidget {
  const WelcomeHubView({
    super.key,
    required this.concepts,
    required this.onOpenConcept,
    required this.onSplitConcept,
    required this.onBrandSecret,
    this.onPortalDiveConcept,
    this.activePortalConceptId,
    this.showBuiltInComposer = true,
  });

  final List<UniverseConceptSpec> concepts;
  final ValueChanged<String> onOpenConcept;
  final ValueChanged<String> onSplitConcept;
  final VoidCallback onBrandSecret;
  final ValueChanged<UniverseConceptSpec>? onPortalDiveConcept;
  final String? activePortalConceptId;
  final bool showBuiltInComposer;

  @override
  State<WelcomeHubView> createState() => _WelcomeHubViewState();
}

class _WelcomeHubViewState extends State<WelcomeHubView> {
  final TextEditingController _composerCtrl = TextEditingController();
  final FocusNode _composerFocus = FocusNode();
  bool _composerFocused = false;

  @override
  void initState() {
    super.initState();
    _composerFocus.addListener(() {
      if (mounted) setState(() => _composerFocused = _composerFocus.hasFocus);
    });
  }

  @override
  void dispose() {
    _composerCtrl.dispose();
    _composerFocus.dispose();
    super.dispose();
  }

  String _greeting(BuildContext context) {
    final l10n = context.l10n;
    final h = DateTime.now().hour;
    if (h >= 5 && h < 12) return l10n.welcomeMorning;
    if (h >= 12 && h < 18) return l10n.welcomeAfternoon;
    return l10n.welcomeEvening;
  }

  Widget _buildCard(BuildContext context, UniverseConceptSpec c) {
    return ConceptHubCard(
      concept: c,
      splitTooltip: context.l10n.actionOpenSplit,
      hideEmblem: widget.activePortalConceptId == c.id,
      onTap: () => widget.onOpenConcept(c.id),
      onSplit: () => widget.onSplitConcept(c.id),
      onPortalDiveReady:
          (c.emblemKind != UniverseEmblemKind.icon &&
              widget.onPortalDiveConcept != null)
          ? () => widget.onPortalDiveConcept!(c)
          : null,
    );
  }

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final l10n = context.l10n;

    return Column(
      children: [
        Expanded(
          child: Center(
            child: SingleChildScrollView(
              padding: const EdgeInsets.symmetric(horizontal: 28, vertical: 20),
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 740),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Container(
                      width: 88,
                      height: 88,
                      alignment: Alignment.center,
                      decoration: BoxDecoration(
                        shape: BoxShape.circle,
                        gradient: RadialGradient(
                          colors: [
                            spec.accentColor.withValues(alpha: 0.18),
                            spec.surfaceColor.withValues(alpha: 0.36),
                          ],
                        ),
                        border: Border.all(
                          color: spec.accentColor.withValues(alpha: 0.34),
                          width: 1.2,
                        ),
                      ),
                      child: RatatoskBrandMark(
                        size: 54,
                        framed: false,
                        onSecretUnlocked: widget.onBrandSecret,
                      ),
                    ),
                    const SizedBox(height: 18),
                    Text(
                      _greeting(context),
                      textAlign: TextAlign.center,
                      style: TextStyle(
                        color: spec.textColor,
                        fontSize: 27,
                        fontWeight: FontWeight.w800,
                        letterSpacing: -0.3,
                      ),
                    ),
                    const SizedBox(height: 6),
                    Text(
                      l10n.welcomeSubtitle,
                      textAlign: TextAlign.center,
                      style: TextStyle(
                        color: spec.subtextColor,
                        fontSize: 14.5,
                        height: 1.35,
                      ),
                    ),
                    const SizedBox(height: 30),

                    // 4 Integrated Universe Concept Cards (2x2 on desktop/tablet, 1 col on mobile)
                    LayoutBuilder(
                      builder: (context, constraints) {
                        final twoCols = constraints.maxWidth >= 520;
                        if (!twoCols) {
                          return Column(
                            children: [
                              for (
                                var i = 0;
                                i < widget.concepts.length;
                                i++
                              ) ...[
                                if (i > 0) const SizedBox(height: 12),
                                _buildCard(context, widget.concepts[i]),
                              ],
                            ],
                          );
                        }
                        return Column(
                          children: [
                            IntrinsicHeight(
                              child: Row(
                                crossAxisAlignment: CrossAxisAlignment.stretch,
                                children: [
                                  Expanded(
                                    child: _buildCard(
                                      context,
                                      widget.concepts[0],
                                    ),
                                  ),
                                  const SizedBox(width: 14),
                                  Expanded(
                                    child: _buildCard(
                                      context,
                                      widget.concepts[1],
                                    ),
                                  ),
                                ],
                              ),
                            ),
                            const SizedBox(height: 14),
                            IntrinsicHeight(
                              child: Row(
                                crossAxisAlignment: CrossAxisAlignment.stretch,
                                children: [
                                  Expanded(
                                    child: _buildCard(
                                      context,
                                      widget.concepts[2],
                                    ),
                                  ),
                                  const SizedBox(width: 14),
                                  Expanded(
                                    child: _buildCard(
                                      context,
                                      widget.concepts[3],
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          ],
                        );
                      },
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),

        // Optional standalone bottom composer bar (disabled when embedded inside ChatWorkspaceView)
        if (widget.showBuiltInComposer)
          Padding(
          padding: const EdgeInsets.fromLTRB(20, 4, 20, 16),
          child: Center(
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 760),
              child: DsLiningShell(
                active: false,
                focused: _composerFocused,
                core: DsSurface(
                  radius: 20,
                  padding: const EdgeInsets.fromLTRB(12, 8, 10, 8),
                  borderColor: _composerFocused
                      ? spec.accentColor.withValues(alpha: 0.65)
                      : null,
                  child: Row(
                    children: [
                      DsIconButton(
                        icon: Icons.attach_file_rounded,
                        onPressed: () {},
                      ),
                      const SizedBox(width: 6),
                      Expanded(
                        child: TextField(
                          controller: _composerCtrl,
                          focusNode: _composerFocus,
                          minLines: 1,
                          maxLines: 4,
                          style: TextStyle(color: spec.textColor, fontSize: 14),
                          decoration: InputDecoration(
                            hintText: l10n.composerPlaceholder,
                            hintStyle: TextStyle(color: spec.subtextColor),
                            border: InputBorder.none,
                            isDense: true,
                          ),
                        ),
                      ),
                      const SizedBox(width: 8),
                      DsIconButton(
                        icon: Icons.arrow_upward_rounded,
                        active: true,
                        onPressed: () {},
                      ),
                    ],
                  ),
                ),
              ),
            ),
          ),
        ),
      ],
    );
  }
}
