import 'dart:convert';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import '../../../data/services/ratatosk_api_client.dart';
import '../../../domain/models/app_theme_spec.dart';
import '../../../domain/models/customization_models.dart';
import '../../../domain/models/user_session.dart';
import '../l10n/locale_controller.dart';

class CommandsTabView extends StatelessWidget {
  const CommandsTabView({
    super.key,
    required this.session,
    required this.api,
    required this.commands,
    required this.onReload,
    required this.onFeedback,
  });

  final UserSession session;
  final RatatoskApiClient api;
  final List<CommandModel> commands;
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
      allowedExtensions: const ['md', 'txt'],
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
      await api.importMarkdownCommands(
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

  Future<void> _openCommandDialog(
    BuildContext context, {
    CommandModel? existing,
  }) async {
    final l10n = context.l10n;
    final nameCtrl = TextEditingController(text: existing?.name ?? '');
    final descCtrl = TextEditingController(text: existing?.description ?? '');
    final contentCtrl = TextEditingController(text: existing?.content ?? '');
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
                existing == null ? l10n.custAddButton : '/${existing.name}',
                style: TextStyle(
                  color: spec.textColor,
                  fontSize: 16,
                  fontWeight: FontWeight.w700,
                ),
              ),
              content: SizedBox(
                width: 480,
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    TextField(
                      controller: nameCtrl,
                      style: TextStyle(color: spec.textColor, fontSize: 13),
                      decoration: InputDecoration(
                        prefixText: '/',
                        labelText: l10n.commandNameField,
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
                        labelText: l10n.commandDescField,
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
                      controller: contentCtrl,
                      maxLines: 6,
                      style: TextStyle(
                        color: spec.textColor,
                        fontSize: 12.5,
                        fontFamily: 'monospace',
                      ),
                      decoration: InputDecoration(
                        labelText: l10n.commandContentField('{{args}}'),
                        alignLabelWithHint: true,
                        hintText: 'Translate concisely into Japanese:\n{{args}}',
                        hintStyle: TextStyle(
                          color: spec.subtextColor.withValues(alpha: 0.55),
                          fontSize: 12,
                        ),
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
                    final payload = <String, dynamic>{
                      'name': name,
                      'description': descCtrl.text.trim(),
                      'content': content,
                    };
                    try {
                      if (existing == null) {
                        payload['is_global'] = isGlobal;
                        payload['is_active'] = true;
                        await api.createCommand(session, payload);
                      } else {
                        await api.updateCommand(session, existing.id, payload);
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

  Future<void> _toggleActive(CommandModel cmd) async {
    try {
      await api.updateCommand(session, cmd.id, {'is_active': !cmd.isActive});
      await onReload();
    } catch (e) {
      onFeedback(
        e.toString().replaceFirst('Exception: ', ''),
        isError: true,
      );
    }
  }

  Future<void> _deleteCommand(CommandModel cmd) async {
    try {
      await api.deleteCommand(session, cmd.id);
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
                l10n.commandsIntro('{{args}}'),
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
              onPressed: () => _openCommandDialog(context),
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
        if (commands.isEmpty)
          Container(
            padding: const EdgeInsets.all(20),
            decoration: BoxDecoration(
              color: spec.headerColor.withValues(alpha: 0.4),
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: spec.borderColor),
            ),
            child: Text(
              l10n.commandsEmpty,
              textAlign: TextAlign.center,
              style: TextStyle(color: spec.subtextColor, fontSize: 13),
            ),
          )
        else
          ...commands.map((cmd) {
            final canMutate = !cmd.isGlobal || session.isAdmin;
            return _CommandCard(
              command: cmd,
              canMutate: canMutate,
              onToggle: canMutate ? () => _toggleActive(cmd) : null,
              onEdit: canMutate
                  ? () => _openCommandDialog(context, existing: cmd)
                  : null,
              onDelete: canMutate ? () => _deleteCommand(cmd) : null,
            );
          }),
      ],
    );
  }
}

class _CommandCard extends StatelessWidget {
  const _CommandCard({
    required this.command,
    required this.canMutate,
    this.onToggle,
    this.onEdit,
    this.onDelete,
  });

  final CommandModel command;
  final bool canMutate;
  final VoidCallback? onToggle;
  final VoidCallback? onEdit;
  final VoidCallback? onDelete;

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    final l10n = context.l10n;

    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.fromLTRB(14, 10, 10, 12),
      decoration: BoxDecoration(
        color:
            spec.headerColor.withValues(alpha: command.isActive ? 0.45 : 0.22),
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: spec.borderColor),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Text(
                '/${command.name}',
                style: TextStyle(
                  color: spec.accentColor,
                  fontSize: 14,
                  fontWeight: FontWeight.w800,
                  fontFamily: 'monospace',
                ),
              ),
              const SizedBox(width: 8),
              if (command.hasArgsPlaceholder) ...[
                _CmdBadge(label: '{{args}}', color: const Color(0xFF38BDF8)),
                const SizedBox(width: 6),
              ],
              _CmdBadge(
                label: command.isGlobal
                    ? l10n.custScopeGlobal
                    : l10n.custScopePersonal,
                color: command.isGlobal
                    ? const Color(0xFFA855F7)
                    : const Color(0xFF10B981),
              ),
              const Spacer(),
              if (canMutate) ...[
                Switch.adaptive(
                  value: command.isActive,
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
          if (command.description != null &&
              command.description!.isNotEmpty) ...[
            Text(
              command.description!,
              style: TextStyle(color: spec.subtextColor, fontSize: 12),
            ),
            const SizedBox(height: 4),
          ],
          const SizedBox(height: 4),
          Text(
            command.content,
            maxLines: 3,
            overflow: TextOverflow.ellipsis,
            style: TextStyle(
              color: spec.textColor.withValues(alpha: 0.85),
              fontSize: 12,
              fontFamily: 'monospace',
              height: 1.35,
            ),
          ),
        ],
      ),
    );
  }
}

class _CmdBadge extends StatelessWidget {
  const _CmdBadge({required this.label, required this.color});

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
