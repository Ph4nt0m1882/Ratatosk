import 'dart:convert';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import '../../../data/services/ratatosk_api_client.dart';
import '../../../domain/models/app_theme_spec.dart';
import '../../../domain/models/customization_models.dart';
import '../../../domain/models/user_session.dart';
import '../l10n/locale_controller.dart';

const List<String> _kSupportedAiTasks = [
  'text-generation',
  'text-to-image',
  'text-to-video',
  'text-to-speech',
];

class RulesTabView extends StatelessWidget {
  const RulesTabView({
    super.key,
    required this.session,
    required this.api,
    required this.rules,
    required this.onReload,
    required this.onFeedback,
  });

  final UserSession session;
  final RatatoskApiClient api;
  final List<RuleModel> rules;
  final Future<void> Function() onReload;
  final void Function(String? message, {bool isError}) onFeedback;

  Future<void> _importMarkdownFiles(BuildContext context) async {
    bool importAsGlobal = false;
    if (session.isAdmin) {
      final choice = await _askImportScopeDialog(context);
      if (choice == null) return;
      importAsGlobal = choice;
    }

    final picked = await FilePicker.platform.pickFiles(
      allowMultiple: true,
      withData: true,
      type: FileType.custom,
      allowedExtensions: const ['md', 'mdc', 'txt'],
    );
    if (picked == null || picked.files.isEmpty) return;

    final payloadFiles = <Map<String, String>>[];
    for (final f in picked.files) {
      if (f.bytes == null) continue;
      final content = utf8.decode(f.bytes!, allowMalformed: true).trim();
      if (content.isNotEmpty) {
        payloadFiles.add({'filename': f.name, 'content': content});
      }
    }
    if (payloadFiles.isEmpty) return;

    try {
      await api.importMarkdownRules(
        session,
        payloadFiles,
        isGlobal: importAsGlobal,
      );
      await onReload();
    } catch (e) {
      onFeedback(
        e.toString().replaceFirst('Exception: ', ''),
        isError: true,
      );
    }
  }

  Future<bool?> _askImportScopeDialog(BuildContext context) {
    final spec = context.appTheme;
    final l10n = context.l10n;
    return showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: spec.surfaceColor,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(14),
          side: BorderSide(color: spec.borderColor),
        ),
        title: Text(
          l10n.custImportMarkdown,
          style: TextStyle(
            color: spec.textColor,
            fontSize: 16,
            fontWeight: FontWeight.w700,
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(null),
            child: Text(
              l10n.commonCancel,
              style: TextStyle(color: spec.subtextColor),
            ),
          ),
          OutlinedButton(
            onPressed: () => Navigator.of(ctx).pop(false),
            child: Text(l10n.custScopePersonal),
          ),
          FilledButton(
            style: FilledButton.styleFrom(
              backgroundColor: spec.accentColor,
              foregroundColor: Colors.white,
            ),
            onPressed: () => Navigator.of(ctx).pop(true),
            child: Text(l10n.custScopeGlobal),
          ),
        ],
      ),
    );
  }

  Future<void> _openRuleDialog(
    BuildContext context, {
    RuleModel? existing,
  }) async {
    final l10n = context.l10n;
    final nameCtrl = TextEditingController(text: existing?.name ?? '');
    final descCtrl = TextEditingController(text: existing?.description ?? '');
    final appRulesCtrl = TextEditingController(
      text: existing?.applicationRules ?? '',
    );
    final filePatternsCtrl = TextEditingController(
      text: existing?.filePatterns.join(', ') ?? '',
    );
    final contentCtrl = TextEditingController(text: existing?.content ?? '');
    String triggerMode = existing?.triggerMode ?? 'always';
    final selectedTasks = Set<String>.from(existing?.targetTasks ?? const []);
    bool isGlobal = existing?.isGlobal ?? false;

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
                existing == null ? l10n.custAddButton : '@${existing.name}',
                style: TextStyle(
                  color: spec.textColor,
                  fontSize: 16,
                  fontWeight: FontWeight.w700,
                ),
              ),
              content: SizedBox(
                width: 520,
                child: SingleChildScrollView(
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      TextField(
                        controller: nameCtrl,
                        style: TextStyle(color: spec.textColor, fontSize: 13),
                        decoration: InputDecoration(
                          labelText: l10n.ruleNameField,
                          labelStyle:
                              TextStyle(color: spec.subtextColor, fontSize: 12),
                          isDense: true,
                          border: OutlineInputBorder(
                            borderRadius: BorderRadius.circular(10),
                          ),
                        ),
                      ),
                      const SizedBox(height: 10),
                      TextField(
                        controller: descCtrl,
                        style: TextStyle(color: spec.textColor, fontSize: 13),
                        decoration: InputDecoration(
                          labelText: l10n.ruleDescField,
                          labelStyle:
                              TextStyle(color: spec.subtextColor, fontSize: 12),
                          isDense: true,
                          border: OutlineInputBorder(
                            borderRadius: BorderRadius.circular(10),
                          ),
                        ),
                      ),
                      const SizedBox(height: 10),
                      DropdownButtonFormField<String>(
                        initialValue: triggerMode,
                        dropdownColor: spec.surfaceColor,
                        style: TextStyle(color: spec.textColor, fontSize: 13),
                        decoration: InputDecoration(
                          labelText: l10n.ruleTriggerField,
                          labelStyle:
                              TextStyle(color: spec.subtextColor, fontSize: 12),
                          isDense: true,
                          border: OutlineInputBorder(
                            borderRadius: BorderRadius.circular(10),
                          ),
                        ),
                        items: [
                          DropdownMenuItem(
                            value: 'always',
                            child: Text(l10n.ruleModeAlways),
                          ),
                          DropdownMenuItem(
                            value: 'auto',
                            child: Text(l10n.ruleModeAuto),
                          ),
                          DropdownMenuItem(
                            value: 'manual',
                            child: Text(l10n.ruleModeManual),
                          ),
                          DropdownMenuItem(
                            value: 'scoped',
                            child: Text(l10n.ruleModeScoped),
                          ),
                        ],
                        onChanged: (val) {
                          if (val != null) {
                            setDialogState(() => triggerMode = val);
                          }
                        },
                      ),
                      if (triggerMode == 'auto') ...[
                        const SizedBox(height: 10),
                        TextField(
                          controller: appRulesCtrl,
                          style: TextStyle(color: spec.textColor, fontSize: 13),
                          decoration: InputDecoration(
                            labelText: l10n.ruleAppRulesField,
                            labelStyle: TextStyle(
                              color: spec.subtextColor,
                              fontSize: 12,
                            ),
                            isDense: true,
                            border: OutlineInputBorder(
                              borderRadius: BorderRadius.circular(10),
                            ),
                          ),
                        ),
                      ],
                      if (triggerMode == 'scoped') ...[
                        const SizedBox(height: 10),
                        TextField(
                          controller: filePatternsCtrl,
                          style: TextStyle(color: spec.textColor, fontSize: 13),
                          decoration: InputDecoration(
                            labelText: l10n.ruleFilePatternsField,
                            labelStyle: TextStyle(
                              color: spec.subtextColor,
                              fontSize: 12,
                            ),
                            isDense: true,
                            border: OutlineInputBorder(
                              borderRadius: BorderRadius.circular(10),
                            ),
                          ),
                        ),
                      ],
                      if (triggerMode != 'manual') ...[
                        const SizedBox(height: 10),
                        Text(
                          l10n.ruleTargetTasksLabel,
                          style: TextStyle(
                            color: spec.subtextColor,
                            fontSize: 12,
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                        const SizedBox(height: 6),
                        Wrap(
                          spacing: 6,
                          runSpacing: 6,
                          children: _kSupportedAiTasks.map((task) {
                            final chosen = selectedTasks.contains(task);
                            return FilterChip(
                              selected: chosen,
                              label: Text(
                                task,
                                style: TextStyle(
                                  fontSize: 11.5,
                                  color: chosen
                                      ? Colors.white
                                      : spec.textColor,
                                ),
                              ),
                              selectedColor: spec.accentColor,
                              checkmarkColor: Colors.white,
                              backgroundColor:
                                  spec.headerColor.withValues(alpha: 0.5),
                              onSelected: (val) {
                                setDialogState(() {
                                  if (val) {
                                    selectedTasks.add(task);
                                  } else {
                                    selectedTasks.remove(task);
                                  }
                                });
                              },
                            );
                          }).toList(),
                        ),
                      ],
                      const SizedBox(height: 12),
                      TextField(
                        controller: contentCtrl,
                        maxLines: 6,
                        style: TextStyle(
                          color: spec.textColor,
                          fontSize: 12.5,
                          fontFamily: 'monospace',
                        ),
                        decoration: InputDecoration(
                          labelText: l10n.ruleContentField,
                          alignLabelWithHint: true,
                          labelStyle:
                              TextStyle(color: spec.subtextColor, fontSize: 12),
                          border: OutlineInputBorder(
                            borderRadius: BorderRadius.circular(10),
                          ),
                        ),
                      ),
                      if (existing == null && session.isAdmin) ...[
                        const SizedBox(height: 8),
                        SwitchListTile.adaptive(
                          contentPadding: EdgeInsets.zero,
                          dense: true,
                          activeTrackColor: spec.accentColor,
                          title: Text(
                            l10n.custGlobalToggle,
                            style:
                                TextStyle(color: spec.textColor, fontSize: 12.5),
                          ),
                          value: isGlobal,
                          onChanged: (v) => setDialogState(() => isGlobal = v),
                        ),
                      ],
                    ],
                  ),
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
                    final name = nameCtrl.text.trim();
                    final content = contentCtrl.text.trim();
                    if (name.isEmpty || content.isEmpty) return;
                    final patterns = filePatternsCtrl.text
                        .split(',')
                        .map((s) => s.trim())
                        .where((s) => s.isNotEmpty)
                        .toList();
                    final payload = <String, dynamic>{
                      'name': name,
                      'description': descCtrl.text.trim(),
                      'content': content,
                      'trigger_mode': triggerMode,
                      'application_rules': appRulesCtrl.text.trim(),
                      'file_patterns':
                          triggerMode == 'scoped' ? patterns : <String>[],
                      'target_tasks': selectedTasks.toList(),
                    };
                    try {
                      if (existing == null) {
                        payload['is_global'] = isGlobal;
                        payload['is_active'] = true;
                        await api.createRule(session, payload);
                      } else {
                        await api.updateRule(session, existing.id, payload);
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

  Future<void> _toggleActive(RuleModel rule) async {
    try {
      await api.updateRule(session, rule.id, {'is_active': !rule.isActive});
      await onReload();
    } catch (e) {
      onFeedback(
        e.toString().replaceFirst('Exception: ', ''),
        isError: true,
      );
    }
  }

  Future<void> _deleteRule(RuleModel rule) async {
    try {
      await api.deleteRule(session, rule.id);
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
                l10n.rulesIntro,
                style: TextStyle(
                  color: spec.subtextColor,
                  fontSize: 12.5,
                  height: 1.4,
                ),
              ),
            ),
            const SizedBox(width: 10),
            OutlinedButton.icon(
              style: OutlinedButton.styleFrom(
                foregroundColor: spec.accentColor,
                side: BorderSide(color: spec.accentColor.withValues(alpha: 0.5)),
                padding:
                    const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(10),
                ),
              ),
              onPressed: () => _importMarkdownFiles(context),
              icon: const Icon(Icons.upload_file_rounded, size: 16),
              label: Text(
                l10n.custImportMarkdown,
                style: const TextStyle(
                  fontSize: 12.5,
                  fontWeight: FontWeight.w700,
                ),
              ),
            ),
            const SizedBox(width: 8),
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
              onPressed: () => _openRuleDialog(context),
              icon: const Icon(Icons.add_rounded, size: 17),
              label: Text(
                l10n.custAddButton,
                style: const TextStyle(
                  fontSize: 12.5,
                  fontWeight: FontWeight.w700,
                ),
              ),
            ),
          ],
        ),
        const SizedBox(height: 14),
        if (rules.isEmpty)
          Container(
            padding: const EdgeInsets.all(20),
            decoration: BoxDecoration(
              color: spec.headerColor.withValues(alpha: 0.4),
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: spec.borderColor),
            ),
            child: Text(
              l10n.rulesEmpty,
              textAlign: TextAlign.center,
              style: TextStyle(color: spec.subtextColor, fontSize: 13),
            ),
          )
        else
          ...rules.map((rule) {
            final canMutate = !rule.isGlobal || session.isAdmin;
            return _RuleCard(
              rule: rule,
              canMutate: canMutate,
              onToggle: canMutate ? () => _toggleActive(rule) : null,
              onEdit:
                  canMutate ? () => _openRuleDialog(context, existing: rule) : null,
              onDelete: canMutate ? () => _deleteRule(rule) : null,
            );
          }),
      ],
    );
  }
}

class _RuleCard extends StatelessWidget {
  const _RuleCard({
    required this.rule,
    required this.canMutate,
    this.onToggle,
    this.onEdit,
    this.onDelete,
  });

  final RuleModel rule;
  final bool canMutate;
  final VoidCallback? onToggle;
  final VoidCallback? onEdit;
  final VoidCallback? onDelete;

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    final l10n = context.l10n;

    final (modeLabel, modeColor) = switch (rule.triggerMode) {
      'auto' => (l10n.ruleModeAuto, const Color(0xFF38BDF8)),
      'manual' => (l10n.ruleModeManual, const Color(0xFFF59E0B)),
      'scoped' => (l10n.ruleModeScoped, const Color(0xFF10B981)),
      _ => (l10n.ruleModeAlways, spec.accentColor),
    };

    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.fromLTRB(14, 10, 10, 12),
      decoration: BoxDecoration(
        color: spec.headerColor.withValues(alpha: rule.isActive ? 0.45 : 0.22),
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: spec.borderColor),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Text(
                rule.triggerMode == 'manual' ? '@${rule.name}' : rule.name,
                style: TextStyle(
                  color: spec.textColor,
                  fontSize: 13.5,
                  fontWeight: FontWeight.w800,
                  fontFamily: 'monospace',
                ),
              ),
              const SizedBox(width: 8),
              _RuleBadge(label: modeLabel, color: modeColor),
              const SizedBox(width: 6),
              _RuleBadge(
                label: rule.isGlobal
                    ? l10n.custScopeGlobal
                    : l10n.custScopePersonal,
                color: rule.isGlobal
                    ? const Color(0xFFA855F7)
                    : const Color(0xFF64748B),
              ),
              const Spacer(),
              if (canMutate) ...[
                Switch.adaptive(
                  value: rule.isActive,
                  activeTrackColor: spec.accentColor,
                  onChanged: onToggle != null ? (_) => onToggle!() : null,
                ),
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
            ],
          ),
          if (rule.description != null && rule.description!.isNotEmpty) ...[
            Text(
              rule.description!,
              style: TextStyle(color: spec.subtextColor, fontSize: 12),
            ),
            const SizedBox(height: 4),
          ],
          if (rule.filePatterns.isNotEmpty || rule.targetTasks.isNotEmpty) ...[
            const SizedBox(height: 4),
            Wrap(
              spacing: 6,
              runSpacing: 4,
              children: [
                ...rule.filePatterns.map(
                  (p) => _RuleBadge(label: p, color: const Color(0xFF0EA5E9)),
                ),
                ...rule.targetTasks.map(
                  (t) => _RuleBadge(label: t, color: const Color(0xFF14B8A6)),
                ),
              ],
            ),
          ],
          const SizedBox(height: 6),
          Text(
            rule.content,
            maxLines: 3,
            overflow: TextOverflow.ellipsis,
            style: TextStyle(
              color: spec.textColor.withValues(alpha: 0.85),
              fontSize: 12,
              height: 1.35,
            ),
          ),
        ],
      ),
    );
  }
}

class _RuleBadge extends StatelessWidget {
  const _RuleBadge({required this.label, required this.color});

  final String label;
  final Color color;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2.5),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.14),
        borderRadius: BorderRadius.circular(7),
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
