import 'package:flutter/material.dart';

import '../../../../../domain/models/app_theme_spec.dart';
import '../../../../../domain/models/customization_models.dart';
import '../../../../core/l10n/locale_controller.dart';

enum AutocompleteTriggerKind {
  slashCommand,
  ruleMention,
}

class ActiveAutocompleteToken {
  const ActiveAutocompleteToken({
    required this.kind,
    required this.query,
    required this.replaceStart,
    required this.replaceEnd,
  });

  final AutocompleteTriggerKind kind;
  final String query;
  final int replaceStart;
  final int replaceEnd;
}

class ComposerAutocompleteItem {
  const ComposerAutocompleteItem({
    required this.kind,
    required this.slug,
    required this.subtitle,
    required this.isGlobal,
    this.badgeLabel,
  });

  final AutocompleteTriggerKind kind;
  final String slug;
  final String subtitle;
  final bool isGlobal;
  final String? badgeLabel;

  String get displayToken =>
      kind == AutocompleteTriggerKind.slashCommand ? '/$slug' : '@$slug';
}

/// Parses the active `/` command (at message start) or `@` rule mention right before the cursor.
ActiveAutocompleteToken? detectAutocompleteToken(
  String fullText,
  TextSelection selection,
) {
  if (fullText.isEmpty) return null;
  final cursor = selection.isValid && selection.baseOffset >= 0
      ? selection.baseOffset.clamp(0, fullText.length)
      : fullText.length;
  final prefix = fullText.substring(0, cursor);

  // 1. Slash command at the very beginning of the message (allowing leading spaces)
  final slashMatch = RegExp(r'^(\s*)/([a-zA-Z0-9_-]*)$').firstMatch(prefix);
  if (slashMatch != null) {
    final leadLen = slashMatch.group(1)!.length;
    return ActiveAutocompleteToken(
      kind: AutocompleteTriggerKind.slashCommand,
      query: slashMatch.group(2)!.toLowerCase(),
      replaceStart: leadLen,
      replaceEnd: cursor,
    );
  }

  // 2. @rule mention anywhere preceded by start-of-string or whitespace
  final mentionMatch =
      RegExp(r'(?:^|\s)@([a-zA-Z0-9_-]*)$').firstMatch(prefix);
  if (mentionMatch != null) {
    final tokenStart = prefix.lastIndexOf('@');
    if (tokenStart >= 0) {
      return ActiveAutocompleteToken(
        kind: AutocompleteTriggerKind.ruleMention,
        query: mentionMatch.group(1)!.toLowerCase(),
        replaceStart: tokenStart,
        replaceEnd: cursor,
      );
    }
  }

  return null;
}

List<ComposerAutocompleteItem> buildAutocompleteSuggestions({
  required ActiveAutocompleteToken token,
  required List<CommandModel> commands,
  required List<RuleModel> rules,
}) {
  final q = token.query;
  if (token.kind == AutocompleteTriggerKind.slashCommand) {
    // Deduplicate personal overrides over global commands of same slug
    final byName = <String, CommandModel>{};
    for (final c in commands) {
      if (!c.isActive) continue;
      final existing = byName[c.name];
      if (existing == null || !c.isGlobal) {
        byName[c.name] = c;
      }
    }
    final filtered = byName.values.where((c) {
      if (q.isEmpty) return true;
      return c.name.toLowerCase().contains(q) ||
          (c.description?.toLowerCase().contains(q) ?? false);
    }).toList()
      ..sort((a, b) => a.name.compareTo(b.name));

    return filtered
        .take(8)
        .map(
          (c) => ComposerAutocompleteItem(
            kind: AutocompleteTriggerKind.slashCommand,
            slug: c.name,
            subtitle: c.description?.isNotEmpty == true
                ? c.description!
                : c.content.replaceAll('\n', ' '),
            isGlobal: c.isGlobal,
            badgeLabel: c.hasArgsPlaceholder ? '{{args}}' : null,
          ),
        )
        .toList();
  }

  // Rule mentions: put 'manual' rules first, then other active rules
  final activeRules = rules.where((r) {
    if (!r.isActive) return false;
    if (q.isEmpty) return true;
    return r.name.toLowerCase().contains(q) ||
        (r.description?.toLowerCase().contains(q) ?? false);
  }).toList()
    ..sort((a, b) {
      final aManual = a.triggerMode == 'manual';
      final bManual = b.triggerMode == 'manual';
      if (aManual != bManual) return aManual ? -1 : 1;
      return a.name.compareTo(b.name);
    });

  return activeRules
      .take(8)
      .map(
        (r) => ComposerAutocompleteItem(
          kind: AutocompleteTriggerKind.ruleMention,
          slug: r.name,
          subtitle: r.description?.isNotEmpty == true
              ? r.description!
              : r.content.replaceAll('\n', ' '),
          isGlobal: r.isGlobal,
          badgeLabel: r.triggerMode,
        ),
      )
      .toList();
}

class ComposerAutocompletePopup extends StatelessWidget {
  const ComposerAutocompletePopup({
    super.key,
    required this.kind,
    required this.items,
    required this.highlightedIndex,
    required this.onSelect,
    this.onOpenManage,
  });

  final AutocompleteTriggerKind kind;
  final List<ComposerAutocompleteItem> items;
  final int highlightedIndex;
  final ValueChanged<ComposerAutocompleteItem> onSelect;
  final VoidCallback? onOpenManage;

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    final l10n = context.l10n;
    final isSlash = kind == AutocompleteTriggerKind.slashCommand;

    return Container(
      margin: const EdgeInsets.only(bottom: 8),
      constraints: const BoxConstraints(maxHeight: 260),
      decoration: BoxDecoration(
        color: spec.surfaceColor.withValues(alpha: 0.98),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(
          color: spec.accentColor.withValues(alpha: 0.45),
        ),
        boxShadow: [
          BoxShadow(
            color: Colors.black.withValues(alpha: 0.2),
            blurRadius: 18,
            offset: const Offset(0, 6),
          ),
        ],
      ),
      clipBehavior: Clip.antiAlias,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
            decoration: BoxDecoration(
              color: spec.headerColor.withValues(alpha: 0.65),
              border: Border(
                bottom: BorderSide(color: spec.borderColor),
              ),
            ),
            child: Row(
              children: [
                Icon(
                  isSlash ? Icons.terminal_rounded : Icons.alternate_email_rounded,
                  size: 15,
                  color: spec.accentColor,
                ),
                const SizedBox(width: 7),
                Text(
                  isSlash
                      ? l10n.composerCommandsHeader
                      : l10n.composerRulesHeader,
                  style: TextStyle(
                    color: spec.textColor,
                    fontSize: 12,
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const Spacer(),
                Text(
                  '↑↓ • Tab / Entrée',
                  style: TextStyle(
                    color: spec.subtextColor,
                    fontSize: 11,
                  ),
                ),
                if (onOpenManage != null) ...[
                  const SizedBox(width: 10),
                  InkWell(
                    borderRadius: BorderRadius.circular(6),
                    onTap: onOpenManage,
                    child: Padding(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 6,
                        vertical: 2,
                      ),
                      child: Text(
                        l10n.composerManageCustomizations,
                        style: TextStyle(
                          color: spec.accentColor,
                          fontSize: 11.5,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                    ),
                  ),
                ],
              ],
            ),
          ),
          Flexible(
            child: ListView.builder(
              shrinkWrap: true,
              padding: const EdgeInsets.symmetric(vertical: 4, horizontal: 6),
              itemCount: items.length,
              itemBuilder: (context, idx) {
                final item = items[idx];
                final isHighlighted = idx == highlightedIndex;
                return Material(
                  color: isHighlighted
                      ? spec.accentColor.withValues(alpha: 0.16)
                      : Colors.transparent,
                  borderRadius: BorderRadius.circular(10),
                  child: InkWell(
                    borderRadius: BorderRadius.circular(10),
                    onTap: () => onSelect(item),
                    child: Padding(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 10,
                        vertical: 8,
                      ),
                      child: Row(
                        children: [
                          Text(
                            item.displayToken,
                            style: TextStyle(
                              color: spec.accentColor,
                              fontSize: 13,
                              fontWeight: FontWeight.w800,
                              fontFamily: 'monospace',
                            ),
                          ),
                          const SizedBox(width: 10),
                          Expanded(
                            child: Text(
                              item.subtitle,
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: TextStyle(
                                color: spec.subtextColor,
                                fontSize: 12,
                              ),
                            ),
                          ),
                          if (item.badgeLabel != null) ...[
                            const SizedBox(width: 8),
                            _SmallChipBadge(
                              label: item.badgeLabel!,
                              color: spec.accentColor,
                            ),
                          ],
                          const SizedBox(width: 6),
                          _SmallChipBadge(
                            label: item.isGlobal
                                ? l10n.custScopeGlobal
                                : l10n.custScopePersonal,
                            color: item.isGlobal
                                ? const Color(0xFFA855F7)
                                : const Color(0xFF10B981),
                          ),
                        ],
                      ),
                    ),
                  ),
                );
              },
            ),
          ),
        ],
      ),
    );
  }
}

class _SmallChipBadge extends StatelessWidget {
  const _SmallChipBadge({
    required this.label,
    required this.color,
  });

  final String label;
  final Color color;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.14),
        borderRadius: BorderRadius.circular(6),
      ),
      child: Text(
        label,
        style: TextStyle(
          color: color,
          fontSize: 10.5,
          fontWeight: FontWeight.w700,
        ),
      ),
    );
  }
}
