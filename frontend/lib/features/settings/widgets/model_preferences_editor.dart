import 'package:material_ui/material_ui.dart';

import '../../../core/l10n/locale_controller.dart';
import '../../../design_system/design_system.dart';
import '../../chat/controllers/chat_controller.dart';
import '../../chat/controllers/model_preferences_controller.dart';
import '../../chat/models/chat_models.dart';
import '../../chat/models/model_preferences.dart';
import '../../chat/widgets/provider_logo_badge.dart';

/// Settings panel to manage `model.yaml` (ordered per-task preferred models
/// across all providers, raw YAML view, and opt-in DB synchronization).
class ModelPreferencesEditor extends StatefulWidget {
  const ModelPreferencesEditor({
    super.key,
    required this.preferences,
    required this.chatController,
  });

  final ModelPreferencesController preferences;
  final ChatController chatController;

  @override
  State<ModelPreferencesEditor> createState() => _ModelPreferencesEditorState();
}

class _ModelPreferencesEditorState extends State<ModelPreferencesEditor> {
  String _selectedTask = 'text-generation';
  bool _rawYamlMode = false;
  bool _addTrayOpen = false;
  String _addSearch = '';
  final TextEditingController _rawYamlCtrl = TextEditingController();
  final TextEditingController _manualIdCtrl = TextEditingController();

  @override
  void initState() {
    super.initState();
    _rawYamlCtrl.text = widget.preferences.rawYaml;
    widget.preferences.addListener(_syncYamlTextIfNotEditing);
  }

  @override
  void dispose() {
    widget.preferences.removeListener(_syncYamlTextIfNotEditing);
    _rawYamlCtrl.dispose();
    _manualIdCtrl.dispose();
    super.dispose();
  }

  void _syncYamlTextIfNotEditing() {
    if (!_rawYamlMode) {
      _rawYamlCtrl.text = widget.preferences.rawYaml;
    }
  }

  String _taskLabel(BuildContext context, String task) {
    final l10n = context.l10n;
    return switch (task) {
      'text-generation' => l10n.modelsTaskText,
      'text-to-image' => l10n.modelsTaskImage,
      'embeddings' => l10n.modelsTaskEmbeddings,
      'text-to-speech' => l10n.modelsTaskTts,
      'speech-to-text' => l10n.modelsTaskStt,
      'text-to-video' => l10n.modelsTaskVideo,
      'text-to-music' => l10n.modelsTaskMusic,
      'realtime-multimodal' => l10n.modelsTaskLive,
      _ => task,
    };
  }

  List<ChatModelOption> _availableForTask(String task) {
    final all = widget.chatController.allModels;
    final matched = all.where((m) => m.tasks.contains(task)).toList();
    return matched.isNotEmpty ? matched : all;
  }

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final l10n = context.l10n;
    final prefs = widget.preferences;
    final chat = widget.chatController;

    return ListenableBuilder(
      listenable: Listenable.merge([prefs, chat, prefs.session]),
      builder: (context, _) {
        final taskCatalog = _availableForTask(_selectedTask);
        final resolved = prefs.data.resolveForTask(_selectedTask, taskCatalog);
        final configuredIds = prefs.modelsForTask(_selectedTask).toSet();
        final q = _addSearch.trim().toLowerCase();
        final addable = taskCatalog
            .where((m) => !configuredIds.contains(m.id))
            .where(
              (m) =>
                  q.isEmpty ||
                  m.displayName.toLowerCase().contains(q) ||
                  m.id.toLowerCase().contains(q) ||
                  m.effectiveProviderLabel.toLowerCase().contains(q),
            )
            .toList();

        return SingleChildScrollView(
          padding: const EdgeInsets.all(24),
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 780),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                DsSectionHeader(
                  title: l10n.modelsSettingsTitle,
                  subtitle: l10n.modelsSettingsSubtitle,
                  trailing: DsSegmentedBar<bool>(
                    selected: _rawYamlMode,
                    onChanged: (raw) {
                      setState(() {
                        _rawYamlMode = raw;
                        if (raw) _rawYamlCtrl.text = prefs.rawYaml;
                      });
                    },
                    items: [
                      (
                        value: false,
                        label: l10n.modelsModeVisual,
                        icon: Icons.view_list_rounded,
                      ),
                      (
                        value: true,
                        label: l10n.modelsModeYaml,
                        icon: Icons.code_rounded,
                      ),
                    ],
                  ),
                ),
                const SizedBox(height: 14),

                // Sync to DB checkbox + local file indicator
                DsSurface(
                  radius: 16,
                  padding: const EdgeInsets.all(14),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Row(
                        children: [
                          Expanded(
                            child: DsSwitch(
                              value: prefs.syncToDb,
                              label: l10n.modelsSyncToDbLabel,
                              onChanged: (v) => prefs.setSyncToDb(v),
                            ),
                          ),
                          if (prefs.isSyncing)
                            const DsLoader(size: 16)
                          else
                            DsStatusPill(
                              icon: prefs.syncToDb
                                  ? Icons.cloud_done_outlined
                                  : Icons.laptop_rounded,
                              color: prefs.syncToDb
                                  ? spec.successColor
                                  : spec.subtextColor,
                              label: prefs.syncToDb
                                  ? l10n.modelsSyncStateCloud
                                  : l10n.modelsSyncStateLocal,
                            ),
                        ],
                      ),
                      if (prefs.localFilePath != null) ...[
                        const SizedBox(height: 6),
                        Text(
                          prefs.localFilePath!,
                          style: TextStyle(
                            color: spec.subtextColor,
                            fontSize: 11.5,
                            fontFamily: 'monospace',
                          ),
                        ),
                      ],
                      if (prefs.syncError != null) ...[
                        const SizedBox(height: 6),
                        Text(
                          prefs.syncError!,
                          style: TextStyle(
                            color: spec.dangerColor,
                            fontSize: 12,
                          ),
                        ),
                      ],
                    ],
                  ),
                ),
                const SizedBox(height: 16),

                if (_rawYamlMode)
                  DsSurface(
                    radius: 16,
                    padding: const EdgeInsets.all(14),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        TextField(
                          controller: _rawYamlCtrl,
                          maxLines: 14,
                          style: TextStyle(
                            color: spec.textColor,
                            fontSize: 12.5,
                            fontFamily: 'monospace',
                            height: 1.45,
                          ),
                          decoration: InputDecoration(
                            filled: true,
                            fillColor: spec.backgroundColor.withValues(
                              alpha: 0.48,
                            ),
                            border: OutlineInputBorder(
                              borderRadius: BorderRadius.circular(12),
                              borderSide: BorderSide(color: spec.borderColor),
                            ),
                            enabledBorder: OutlineInputBorder(
                              borderRadius: BorderRadius.circular(12),
                              borderSide: BorderSide(color: spec.borderColor),
                            ),
                            focusedBorder: OutlineInputBorder(
                              borderRadius: BorderRadius.circular(12),
                              borderSide: BorderSide(
                                color: spec.accentColor,
                                width: 1.5,
                              ),
                            ),
                          ),
                        ),
                        const SizedBox(height: 12),
                        Align(
                          alignment: Alignment.centerRight,
                          child: DsButton(
                            label: l10n.modelsSaveYaml,
                            feedbackLabel: l10n.themeSaved,
                            icon: Icons.save_outlined,
                            variant: DsButtonVariant.primary,
                            onPressed: () =>
                                prefs.saveRawYaml(_rawYamlCtrl.text),
                          ),
                        ),
                      ],
                    ),
                  )
                else ...[
                  // Task filter chips
                  Wrap(
                    spacing: 8,
                    runSpacing: 8,
                    children: [
                      for (final task in kModelPreferenceTasks)
                        _TaskChip(
                          label: _taskLabel(context, task),
                          count: prefs.modelsForTask(task).length,
                          selected: _selectedTask == task,
                          onTap: () => setState(() {
                            _selectedTask = task;
                            _addSearch = '';
                          }),
                        ),
                    ],
                  ),
                  const SizedBox(height: 14),

                  // Ordered list of user-preferred models for the chosen task
                  DsSurface(
                    radius: 16,
                    padding: const EdgeInsets.all(14),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        Row(
                          children: [
                            Expanded(
                              child: Text(
                                '${_taskLabel(context, _selectedTask)} · ${l10n.modelsOrderHint}',
                                style: TextStyle(
                                  color: spec.subtextColor,
                                  fontSize: 12,
                                  fontWeight: FontWeight.w600,
                                ),
                              ),
                            ),
                            DsButton(
                              label: l10n.modelsAddButton,
                              icon: _addTrayOpen
                                  ? Icons.expand_less_rounded
                                  : Icons.add_rounded,
                              compact: true,
                              variant: DsButtonVariant.primary,
                              onPressed: () =>
                                  setState(() => _addTrayOpen = !_addTrayOpen),
                            ),
                          ],
                        ),
                        const SizedBox(height: 10),
                        if (resolved.isEmpty)
                          Padding(
                            padding: const EdgeInsets.symmetric(vertical: 14),
                            child: Text(
                              l10n.modelsTaskEmpty,
                              textAlign: TextAlign.center,
                              style: TextStyle(
                                color: spec.subtextColor,
                                fontSize: 12.5,
                              ),
                            ),
                          )
                        else
                          for (var i = 0; i < resolved.length; i++)
                            _OrderedPreferenceRow(
                              index: i,
                              total: resolved.length,
                              item: resolved[i],
                              apiClient: prefs.session.api,
                              defaultBadge: l10n.modelsDefaultBadge,
                              deprecatedLabel:
                                  resolved[i].liveModel?.deprecationNote ??
                                  l10n.modelsStatusDeprecated,
                              removedLabel: l10n.modelsStatusRemoved,
                              onMoveUp: i > 0
                                  ? () =>
                                        prefs.moveModel(_selectedTask, i, i - 1)
                                  : null,
                              onMoveDown: i < resolved.length - 1
                                  ? () =>
                                        prefs.moveModel(_selectedTask, i, i + 1)
                                  : null,
                              onRemove: () => prefs.removeModel(
                                _selectedTask,
                                resolved[i].modelId,
                              ),
                            ),

                        // Sliding Add-Model Drawer (no modal!)
                        DsSlideReveal(
                          visible: _addTrayOpen,
                          fromTop: true,
                          child: Container(
                            margin: const EdgeInsets.only(top: 12),
                            padding: const EdgeInsets.all(12),
                            decoration: BoxDecoration(
                              color: spec.backgroundColor.withValues(
                                alpha: 0.45,
                              ),
                              borderRadius: BorderRadius.circular(14),
                              border: Border.all(color: spec.borderColor),
                            ),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.stretch,
                              children: [
                                DsTextField(
                                  hint: l10n.chatFilterModelsHint,
                                  prefixIcon: Icons.search_rounded,
                                  onChanged: (v) =>
                                      setState(() => _addSearch = v),
                                ),
                                const SizedBox(height: 8),
                                if (addable.isNotEmpty)
                                  ConstrainedBox(
                                    constraints: const BoxConstraints(
                                      maxHeight: 200,
                                    ),
                                    child: ListView.builder(
                                      shrinkWrap: true,
                                      itemCount: addable.length,
                                      itemBuilder: (_, idx) {
                                        final m = addable[idx];
                                        return Padding(
                                          padding: const EdgeInsets.symmetric(
                                            vertical: 2,
                                          ),
                                          child: Row(
                                            children: [
                                              ProviderLogoBadge(
                                                providerId: m.modelLogoSlug,
                                                apiClient: prefs.session.api,
                                                size: 16,
                                              ),
                                              const SizedBox(width: 8),
                                              Expanded(
                                                child: Text(
                                                  '${m.displayName} (${m.effectiveProviderLabel})',
                                                  maxLines: 1,
                                                  overflow:
                                                      TextOverflow.ellipsis,
                                                  style: TextStyle(
                                                    color: spec.textColor,
                                                    fontSize: 12.5,
                                                  ),
                                                ),
                                              ),
                                              DsIconButton(
                                                icon: Icons.add_circle_outline_rounded,
                                                size: 17,
                                                color: spec.accentColor,
                                                onPressed: () => prefs.addModel(
                                                  _selectedTask,
                                                  m.id,
                                                ),
                                              ),
                                            ],
                                          ),
                                        );
                                      },
                                    ),
                                  ),
                                const SizedBox(height: 8),
                                Row(
                                  children: [
                                    Expanded(
                                      child: DsTextField(
                                        controller: _manualIdCtrl,
                                        hint: l10n.modelsManualIdHint,
                                        prefixIcon: Icons.edit_outlined,
                                        onSubmitted: (v) {
                                          if (v.trim().isNotEmpty) {
                                            prefs.addModel(_selectedTask, v);
                                            _manualIdCtrl.clear();
                                          }
                                        },
                                      ),
                                    ),
                                    const SizedBox(width: 8),
                                    DsButton(
                                      label: l10n.modelsAddButton,
                                      compact: true,
                                      onPressed: () {
                                        final v = _manualIdCtrl.text.trim();
                                        if (v.isEmpty) return;
                                        prefs.addModel(_selectedTask, v);
                                        _manualIdCtrl.clear();
                                      },
                                    ),
                                  ],
                                ),
                              ],
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
                ],
              ],
            ),
          ),
        );
      },
    );
  }
}

class _TaskChip extends StatelessWidget {
  const _TaskChip({
    required this.label,
    required this.count,
    required this.selected,
    required this.onTap,
  });

  final String label;
  final int count;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    return GestureDetector(
      onTap: onTap,
      child: MouseRegion(
        cursor: SystemMouseCursors.click,
        child: AnimatedContainer(
          duration: DsMotion.micro,
          curve: DsMotion.organic,
          padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 7),
          decoration: BoxDecoration(
            color: selected
                ? spec.accentColor.withValues(alpha: 0.16)
                : spec.surfaceColor.withValues(alpha: 0.55),
            borderRadius: BorderRadius.circular(11),
            border: Border.all(
              color: selected ? spec.accentColor : spec.borderColor,
            ),
          ),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(
                label,
                style: TextStyle(
                  color: selected ? spec.textColor : spec.subtextColor,
                  fontSize: 12,
                  fontWeight: selected ? FontWeight.w700 : FontWeight.w500,
                ),
              ),
              if (count > 0) ...[
                const SizedBox(width: 6),
                Text(
                  '$count',
                  style: spec.tabular(
                    TextStyle(
                      color: selected ? spec.accentColor : spec.subtextColor,
                      fontSize: 11,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }
}

class _OrderedPreferenceRow extends StatelessWidget {
  const _OrderedPreferenceRow({
    required this.index,
    required this.total,
    required this.item,
    required this.apiClient,
    required this.defaultBadge,
    required this.deprecatedLabel,
    required this.removedLabel,
    required this.onMoveUp,
    required this.onMoveDown,
    required this.onRemove,
  });

  final int index;
  final int total;
  final ResolvedPreferredModel item;
  final dynamic apiClient;
  final String defaultBadge;
  final String deprecatedLabel;
  final String removedLabel;
  final VoidCallback? onMoveUp;
  final VoidCallback? onMoveDown;
  final VoidCallback onRemove;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final removed = item.state == ModelAvailabilityState.removed;
    final deprecated = item.state == ModelAvailabilityState.deprecated;

    return Container(
      margin: const EdgeInsets.symmetric(vertical: 3),
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
      decoration: BoxDecoration(
        color: spec.backgroundColor.withValues(alpha: 0.42),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(
          color: removed
              ? spec.dangerColor.withValues(alpha: 0.45)
              : (deprecated
                    ? spec.warningColor.withValues(alpha: 0.45)
                    : spec.borderColor),
        ),
      ),
      child: Row(
        children: [
          SizedBox(
            width: 26,
            child: Text(
              '#${index + 1}',
              style: spec.tabular(
                TextStyle(
                  color: index == 0 ? spec.accentColor : spec.subtextColor,
                  fontSize: 12,
                  fontWeight: FontWeight.w800,
                ),
              ),
            ),
          ),
          if (removed)
            Tooltip(
              message: removedLabel,
              child: Icon(Icons.block_rounded, size: 17, color: spec.dangerColor),
            )
          else if (deprecated)
            Tooltip(
              message: deprecatedLabel,
              child: Icon(
                Icons.warning_amber_rounded,
                size: 17,
                color: spec.warningColor,
              ),
            )
          else
            ProviderLogoBadge(
              providerId: item.liveModel!.modelLogoSlug,
              apiClient: apiClient,
              size: 17,
            ),
          const SizedBox(width: 10),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Flexible(
                      child: Text(
                        item.displayName,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          color: spec.textColor,
                          fontSize: 13,
                          fontWeight: FontWeight.w600,
                          decoration: removed
                              ? TextDecoration.lineThrough
                              : TextDecoration.none,
                        ),
                      ),
                    ),
                    if (index == 0 && !removed) ...[
                      const SizedBox(width: 8),
                      DsStatusPill(
                        icon: Icons.star_rounded,
                        label: defaultBadge,
                        color: spec.accentColor,
                      ),
                    ],
                  ],
                ),
                Text(
                  removed
                      ? removedLabel
                      : (deprecated ? deprecatedLabel : item.modelId),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    color: removed
                        ? spec.dangerColor
                        : (deprecated ? spec.warningColor : spec.subtextColor),
                    fontSize: 11,
                  ),
                ),
              ],
            ),
          ),
          DsIconButton(
            icon: Icons.keyboard_arrow_up_rounded,
            size: 17,
            onPressed: onMoveUp,
          ),
          DsIconButton(
            icon: Icons.keyboard_arrow_down_rounded,
            size: 17,
            onPressed: onMoveDown,
          ),
          DsIconButton(
            icon: Icons.close_rounded,
            size: 16,
            color: spec.dangerColor,
            onPressed: onRemove,
          ),
        ],
      ),
    );
  }
}
