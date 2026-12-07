import 'package:flutter/material.dart';

import '../../../data/services/ratatosk_api_client.dart';
import '../../../domain/models/app_theme_spec.dart';
import '../../../domain/models/customization_models.dart';
import '../../../domain/models/user_session.dart';
import '../l10n/locale_controller.dart';

class PersonaTabView extends StatelessWidget {
  const PersonaTabView({
    super.key,
    required this.session,
    required this.api,
    required this.facets,
    required this.onReload,
    required this.onFeedback,
  });

  final UserSession session;
  final RatatoskApiClient api;
  final List<PersonaFacetModel> facets;
  final Future<void> Function() onReload;
  final void Function(String? message, {bool isError}) onFeedback;

  Future<void> _openEditor(
    BuildContext context, {
    PersonaFacetModel? existing,
  }) async {
    final l10n = context.l10n;
    final titleCtrl = TextEditingController(text: existing?.title ?? '');
    final itemsCtrl = TextEditingController(
      text: existing?.items.join('\n') ?? '',
    );
    bool isCore = existing?.isCore ?? true;

    final saved = await showDialog<bool>(
      context: context,
      builder: (ctx) {
        final spec = ctx.appTheme;
        return StatefulBuilder(
          builder: (ctx, setDialogState) {
            return AlertDialog(
              backgroundColor: spec.surfaceColor,
              shape: RoundedRectangleBorder(
                borderRadius: BorderRadius.circular(16),
                side: BorderSide(color: spec.borderColor),
              ),
              title: Text(
                existing == null ? l10n.personaAddButton : existing.title,
                style: TextStyle(
                  color: spec.textColor,
                  fontSize: 16,
                  fontWeight: FontWeight.w700,
                ),
              ),
              content: SizedBox(
                width: 460,
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    TextField(
                      controller: titleCtrl,
                      style: TextStyle(color: spec.textColor, fontSize: 13),
                      decoration: InputDecoration(
                        labelText: l10n.personaTitleField,
                        labelStyle:
                            TextStyle(color: spec.subtextColor, fontSize: 12),
                        isDense: true,
                        border: OutlineInputBorder(
                          borderRadius: BorderRadius.circular(10),
                        ),
                      ),
                    ),
                    const SizedBox(height: 12),
                    TextField(
                      controller: itemsCtrl,
                      maxLines: 5,
                      style: TextStyle(color: spec.textColor, fontSize: 13),
                      decoration: InputDecoration(
                        labelText: l10n.personaItemsField,
                        alignLabelWithHint: true,
                        labelStyle:
                            TextStyle(color: spec.subtextColor, fontSize: 12),
                        border: OutlineInputBorder(
                          borderRadius: BorderRadius.circular(10),
                        ),
                      ),
                    ),
                    const SizedBox(height: 10),
                    SwitchListTile.adaptive(
                      contentPadding: EdgeInsets.zero,
                      dense: true,
                      activeTrackColor: spec.accentColor,
                      title: Text(
                        l10n.personaCoreToggle,
                        style: TextStyle(color: spec.textColor, fontSize: 12.5),
                      ),
                      value: isCore,
                      onChanged: (val) => setDialogState(() => isCore = val),
                    ),
                  ],
                ),
              ),
              actions: [
                TextButton(
                  onPressed: () => Navigator.of(ctx).pop(false),
                  child: Text(
                    l10n.commonCancel,
                    style: TextStyle(color: spec.subtextColor),
                  ),
                ),
                FilledButton(
                  style: FilledButton.styleFrom(
                    backgroundColor: spec.accentColor,
                    foregroundColor: Colors.white,
                  ),
                  onPressed: () async {
                    final title = titleCtrl.text.trim();
                    final items = itemsCtrl.text
                        .split('\n')
                        .map((s) => s.replaceFirst(RegExp(r'^[-*•]\s*'), '').trim())
                        .where((s) => s.isNotEmpty)
                        .toList();
                    if (title.isEmpty || items.isEmpty) return;
                    try {
                      if (existing == null) {
                        await api.createPersonaFacet(session, {
                          'title': title,
                          'items': items,
                          'is_core': isCore,
                        });
                      } else {
                        await api.updatePersonaFacet(session, existing.id, {
                          'title': title,
                          'items': items,
                          'is_core': isCore,
                        });
                      }
                      if (ctx.mounted) Navigator.of(ctx).pop(true);
                    } catch (e) {
                      onFeedback(
                        e.toString().replaceFirst('Exception: ', ''),
                        isError: true,
                      );
                    }
                  },
                  child: Text(l10n.commonSave),
                ),
              ],
            );
          },
        );
      },
    );

    if (saved == true) {
      await onReload();
    }
  }

  Future<void> _deleteFacet(PersonaFacetModel facet) async {
    try {
      await api.deletePersonaFacet(session, facet.id);
      await onReload();
    } catch (e) {
      onFeedback(
        e.toString().replaceFirst('Exception: ', ''),
        isError: true,
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    final l10n = context.l10n;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            Expanded(
              child: Text(
                l10n.personaIntro,
                style: TextStyle(
                  color: spec.subtextColor,
                  fontSize: 12.5,
                  height: 1.4,
                ),
              ),
            ),
            const SizedBox(width: 12),
            FilledButton.icon(
              style: FilledButton.styleFrom(
                backgroundColor: spec.accentColor,
                foregroundColor: Colors.white,
                padding:
                    const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(10),
                ),
              ),
              onPressed: () => _openEditor(context),
              icon: const Icon(Icons.add_rounded, size: 17),
              label: Text(
                l10n.personaAddButton,
                style: const TextStyle(
                  fontSize: 12.5,
                  fontWeight: FontWeight.w700,
                ),
              ),
            ),
          ],
        ),
        const SizedBox(height: 14),
        if (facets.isEmpty)
          Container(
            padding: const EdgeInsets.all(20),
            decoration: BoxDecoration(
              color: spec.headerColor.withValues(alpha: 0.4),
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: spec.borderColor),
            ),
            child: Text(
              l10n.personaEmpty,
              textAlign: TextAlign.center,
              style: TextStyle(color: spec.subtextColor, fontSize: 13),
            ),
          )
        else
          ...facets.map(
            (facet) => _PersonaFacetCard(
              facet: facet,
              onEdit: () => _openEditor(context, existing: facet),
              onDelete: () => _deleteFacet(facet),
            ),
          ),
      ],
    );
  }
}

class _PersonaFacetCard extends StatelessWidget {
  const _PersonaFacetCard({
    required this.facet,
    required this.onEdit,
    required this.onDelete,
  });

  final PersonaFacetModel facet;
  final VoidCallback onEdit;
  final VoidCallback onDelete;

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    final l10n = context.l10n;
    final badgeColor = facet.isCore
        ? const Color(0xFFF59E0B)
        : const Color(0xFF38BDF8);

    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.fromLTRB(14, 12, 10, 12),
      decoration: BoxDecoration(
        color: spec.headerColor.withValues(alpha: 0.42),
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: spec.borderColor),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(
                facet.isCore ? Icons.star_rounded : Icons.hub_outlined,
                size: 16,
                color: badgeColor,
              ),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  facet.title,
                  style: TextStyle(
                    color: spec.textColor,
                    fontSize: 14,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                decoration: BoxDecoration(
                  color: badgeColor.withValues(alpha: 0.15),
                  borderRadius: BorderRadius.circular(8),
                ),
                child: Text(
                  facet.isCore
                      ? l10n.personaCoreBadge
                      : l10n.personaSemanticBadge,
                  style: TextStyle(
                    color: badgeColor,
                    fontSize: 11,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              const SizedBox(width: 4),
              IconButton(
                tooltip: l10n.custEditTooltip,
                visualDensity: VisualDensity.compact,
                onPressed: onEdit,
                icon: Icon(
                  Icons.edit_outlined,
                  size: 17,
                  color: spec.subtextColor,
                ),
              ),
              IconButton(
                tooltip: l10n.commonDelete,
                visualDensity: VisualDensity.compact,
                onPressed: onDelete,
                icon: Icon(
                  Icons.delete_outline_rounded,
                  size: 17,
                  color: spec.subtextColor,
                ),
              ),
            ],
          ),
          const SizedBox(height: 6),
          ...facet.items.map(
            (item) => Padding(
              padding: const EdgeInsets.only(left: 6, top: 3),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    '• ',
                    style: TextStyle(
                      color: spec.accentColor,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  Expanded(
                    child: Text(
                      item,
                      style: TextStyle(
                        color: spec.textColor.withValues(alpha: 0.9),
                        fontSize: 12.5,
                        height: 1.35,
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}
