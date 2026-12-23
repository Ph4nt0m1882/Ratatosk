import 'package:file_picker/file_picker.dart';
import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../../../core/l10n/locale_controller.dart';
import '../../../design_system/design_system.dart';
import '../controllers/chat_controller.dart';
import '../models/chat_models.dart';
import 'chat_model_picker_tray.dart';
import 'provider_logo_badge.dart';

/// Signature Lining-wrapped Chat Composer:
/// - Keeps focus & state across Welcome Hub <-> Active Conversation
/// - Live `/` commands & `@` rules autocomplete drawer (`DsSlideReveal`)
/// - Sliding Model selector (grouped with recommended star & tabular prices)
/// - Beginner-first expandable Options drawer (Search, History, Tools, Temperature)
/// - File upload drafts (`FilePicker` -> `/db/attachments/upload`)
/// - Enter to send, Shift+Enter for newline, Send morphs into Stop while streaming.
class ChatComposerBar extends StatefulWidget {
  const ChatComposerBar({
    super.key,
    required this.controller,
    required this.authenticated,
    this.onRequestSignIn,
    this.onOpenModelSettings,
  });

  final ChatController controller;
  final bool authenticated;
  final VoidCallback? onRequestSignIn;
  final VoidCallback? onOpenModelSettings;

  @override
  State<ChatComposerBar> createState() => _ChatComposerBarState();
}

class _ChatComposerBarState extends State<ChatComposerBar> {
  final TextEditingController _textCtrl = TextEditingController();
  final FocusNode _focusNode = FocusNode();

  bool _focused = false;
  bool _modelsOpen = false;
  bool _optionsOpen = false;

  @override
  void initState() {
    super.initState();
    _focusNode.addListener(() {
      if (mounted) setState(() => _focused = _focusNode.hasFocus);
    });
  }

  @override
  void dispose() {
    _textCtrl.dispose();
    _focusNode.dispose();
    super.dispose();
  }

  List<ComposerSuggestion> _activeSuggestions() {
    final val = _textCtrl.text;
    final match = RegExp(r'(?:^|\s)([/@])([a-zA-Z0-9_-]*)$').firstMatch(val);
    if (match == null) return const [];
    final prefix = match.group(1)!;
    final query = match.group(2)!.toLowerCase();
    final source = prefix == '/'
        ? widget.controller.slashCommands
        : widget.controller.atRules;
    return source
        .where((s) => query.isEmpty || s.slug.toLowerCase().contains(query))
        .take(6)
        .toList();
  }

  void _applySuggestion(ComposerSuggestion item) {
    final val = _textCtrl.text;
    final replaced = val.replaceFirst(
      RegExp(r'([/@])([a-zA-Z0-9_-]*)$'),
      '${item.prefix}${item.slug} ',
    );
    _textCtrl.value = TextEditingValue(
      text: replaced,
      selection: TextSelection.collapsed(offset: replaced.length),
    );
    setState(() {});
    _focusNode.requestFocus();
  }

  Future<void> _pickFile() async {
    if (!widget.authenticated) {
      widget.onRequestSignIn?.call();
      return;
    }
    final picked = await FilePicker.platform.pickFiles(withData: true);
    if (picked == null || picked.files.isEmpty) return;
    final file = picked.files.first;
    final bytes = file.bytes;
    if (bytes == null || bytes.isEmpty) return;
    await widget.controller.uploadDraftFile(
      filename: file.name,
      bytes: bytes,
    );
  }

  void _submit() {
    if (!widget.authenticated) {
      widget.onRequestSignIn?.call();
      return;
    }
    if (widget.controller.isStreaming) {
      widget.controller.stopStreaming();
      return;
    }
    final text = _textCtrl.text;
    if (text.trim().isEmpty && widget.controller.draftAttachments.isEmpty) {
      return;
    }
    _textCtrl.clear();
    setState(() {
      _modelsOpen = false;
      _optionsOpen = false;
    });
    widget.controller.sendMessage(text);
  }

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final l10n = context.l10n;
    final chat = widget.controller;

    return ListenableBuilder(
      listenable: chat,
      builder: (context, _) {
        final suggestions = _activeSuggestions();
        final model = chat.selectedModel;
        final hasLiningTop =
            suggestions.isNotEmpty ||
            _modelsOpen ||
            _optionsOpen ||
            chat.draftAttachments.isNotEmpty;

        return Padding(
          padding: const EdgeInsets.fromLTRB(20, 4, 20, 14),
          child: Center(
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 780),
              child: DsLiningShell(
                active: hasLiningTop,
                focused: _focused,
                topLining: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    // 1. Live `/` & `@` Autocomplete Tray
                    DsSlideReveal(
                      visible: suggestions.isNotEmpty,
                      fromTop: false,
                      child: Padding(
                        padding: const EdgeInsets.fromLTRB(6, 4, 6, 6),
                        child: Wrap(
                          spacing: 6,
                          runSpacing: 6,
                          children: suggestions.map((s) {
                            return DsButton(
                              label: '${s.prefix}${s.slug}',
                              compact: true,
                              onPressed: () => _applySuggestion(s),
                            );
                          }).toList(),
                        ),
                      ),
                    ),

                    // 2. Sliding 2-tier Model Picker (Preferred model.yaml + Provider Accordions)
                    DsSlideReveal(
                      visible: _modelsOpen,
                      fromTop: false,
                      child: ChatModelPickerTray(
                        controller: chat,
                        isOpen: _modelsOpen,
                        onOpenModelSettings: widget.onOpenModelSettings != null
                            ? () {
                                setState(() => _modelsOpen = false);
                                widget.onOpenModelSettings!();
                              }
                            : null,
                        onSelect: (id) {
                          chat.selectModel(id);
                          setState(() => _modelsOpen = false);
                        },
                      ),
                    ),

                    // 3. Sliding Beginner-First Options Drawer
                    DsSlideReveal(
                      visible: _optionsOpen,
                      fromTop: false,
                      child: _ComposerOptionsTray(controller: chat),
                    ),

                    // 4. Uploaded Draft Attachments Strip
                    if (chat.draftAttachments.isNotEmpty)
                      Padding(
                        padding: const EdgeInsets.fromLTRB(8, 4, 8, 6),
                        child: Wrap(
                          spacing: 6,
                          runSpacing: 6,
                          children: chat.draftAttachments.map((att) {
                            return Container(
                              padding: const EdgeInsets.fromLTRB(10, 4, 6, 4),
                              decoration: BoxDecoration(
                                color: spec.surfaceColor.withValues(alpha: 0.72),
                                borderRadius: BorderRadius.circular(10),
                                border: Border.all(color: spec.borderColor),
                              ),
                              child: Row(
                                mainAxisSize: MainAxisSize.min,
                                children: [
                                  Icon(
                                    att.isImage
                                        ? Icons.image_outlined
                                        : Icons.attach_file_rounded,
                                    size: 14,
                                    color: spec.accentColor,
                                  ),
                                  const SizedBox(width: 6),
                                  Text(
                                    att.filename,
                                    style: TextStyle(
                                      color: spec.textColor,
                                      fontSize: 12,
                                    ),
                                  ),
                                  const SizedBox(width: 4),
                                  GestureDetector(
                                    onTap: () =>
                                        chat.removeDraftAttachment(att.id),
                                    child: Icon(
                                      Icons.close_rounded,
                                      size: 14,
                                      color: spec.subtextColor,
                                    ),
                                  ),
                                ],
                              ),
                            );
                          }).toList(),
                        ),
                      ),
                  ],
                ),
                core: DsSurface(
                  radius: 20,
                  padding: const EdgeInsets.fromLTRB(10, 8, 10, 8),
                  borderColor: _focused
                      ? spec.accentColor.withValues(alpha: 0.65)
                      : null,
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Row(
                        crossAxisAlignment: CrossAxisAlignment.end,
                        children: [
                          DsIconButton(
                            icon: chat.isUploadingAttachment
                                ? Icons.hourglass_top_rounded
                                : Icons.attach_file_rounded,
                            tooltip: l10n.chatAttachTooltip,
                            onPressed: chat.isUploadingAttachment
                                ? null
                                : _pickFile,
                          ),
                          const SizedBox(width: 6),
                          Expanded(
                            child: CallbackShortcuts(
                              bindings: {
                                const SingleActivator(LogicalKeyboardKey.enter):
                                    _submit,
                              },
                              child: TextField(
                                controller: _textCtrl,
                                focusNode: _focusNode,
                                minLines: 1,
                                maxLines: 5,
                                onChanged: (_) => setState(() {}),
                                style: TextStyle(
                                  color: spec.textColor,
                                  fontSize: 14,
                                ),
                                decoration: InputDecoration(
                                  hintText: widget.authenticated
                                      ? l10n.composerPlaceholder
                                      : l10n.chatConnectPromptHint,
                                  hintStyle: TextStyle(
                                    color: spec.subtextColor,
                                  ),
                                  border: InputBorder.none,
                                  isDense: true,
                                  contentPadding: const EdgeInsets.symmetric(
                                    vertical: 8,
                                  ),
                                ),
                              ),
                            ),
                          ),
                          const SizedBox(width: 8),
                          DsIconButton(
                            icon: chat.isStreaming
                                ? Icons.stop_rounded
                                : Icons.arrow_upward_rounded,
                            tooltip: chat.isStreaming
                                ? l10n.chatStopTooltip
                                : l10n.chatSendTooltip,
                            active: true,
                            color: chat.isStreaming ? spec.dangerColor : null,
                            onPressed: _submit,
                          ),
                        ],
                      ),
                      const SizedBox(height: 6),
                      Row(
                        children: [
                          GestureDetector(
                            onTap: () {
                              if (!widget.authenticated) {
                                widget.onRequestSignIn?.call();
                                return;
                              }
                              if (chat.models.isEmpty) {
                                chat.refreshModels();
                              }
                              setState(() {
                                _modelsOpen = !_modelsOpen;
                                if (_modelsOpen) _optionsOpen = false;
                              });
                            },
                            child: MouseRegion(
                              cursor: SystemMouseCursors.click,
                              child: AnimatedContainer(
                                duration: DsMotion.micro,
                                curve: DsMotion.organic,
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 10,
                                  vertical: 6,
                                ),
                                decoration: BoxDecoration(
                                  color: _modelsOpen
                                      ? spec.accentColor
                                      : Colors.transparent,
                                  borderRadius: BorderRadius.circular(10),
                                  border: Border.all(
                                    color: _modelsOpen
                                        ? spec.accentColor
                                        : spec.borderColor.withValues(
                                            alpha: 0.55,
                                          ),
                                  ),
                                ),
                                child: Row(
                                  mainAxisSize: MainAxisSize.min,
                                  children: [
                                    if (model != null && model.isDeprecated)
                                      Icon(
                                        Icons.warning_amber_rounded,
                                        size: 15,
                                        color: _modelsOpen
                                            ? spec.onAccent
                                            : spec.warningColor,
                                      )
                                    else if (model != null)
                                      ProviderLogoBadge(
                                        providerId: model.modelLogoSlug,
                                        apiClient: chat.session.api,
                                        size: 15,
                                        color: _modelsOpen ? false : null,
                                        monochromeTint: _modelsOpen
                                            ? spec.onAccent
                                            : null,
                                      )
                                    else
                                      Icon(
                                        Icons.auto_awesome_outlined,
                                        size: 15,
                                        color: _modelsOpen
                                            ? spec.onAccent
                                            : spec.textColor,
                                      ),
                                    const SizedBox(width: 7),
                                    ConstrainedBox(
                                      constraints: const BoxConstraints(
                                        maxWidth: 220,
                                      ),
                                      child: Text(
                                        model?.displayName ??
                                            l10n.chatSelectModel,
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: TextStyle(
                                          color: _modelsOpen
                                              ? spec.onAccent
                                              : spec.textColor,
                                          fontSize: 12.5,
                                          fontWeight: FontWeight.w600,
                                        ),
                                      ),
                                    ),
                                    const SizedBox(width: 4),
                                    Icon(
                                      _modelsOpen
                                          ? Icons.expand_less_rounded
                                          : Icons.expand_more_rounded,
                                      size: 15,
                                      color: _modelsOpen
                                          ? spec.onAccent
                                          : spec.subtextColor,
                                    ),
                                  ],
                                ),
                              ),
                            ),
                          ),
                          const SizedBox(width: 6),
                          DsButton(
                            label: l10n.chatOptionsButton,
                            icon: Icons.tune_rounded,
                            variant: _optionsOpen
                                ? DsButtonVariant.primary
                                : DsButtonVariant.ghost,
                            compact: true,
                            onPressed: () {
                              setState(() {
                                _optionsOpen = !_optionsOpen;
                                if (_optionsOpen) _modelsOpen = false;
                              });
                            },
                          ),
                          const Spacer(),
                          if (chat.searchMode != 'no_search')
                            DsStatusPill(
                              icon: Icons.public_rounded,
                              label: chat.searchMode == 'full_search'
                                  ? l10n.chatSearchFull
                                  : l10n.chatSearchStandard,
                            ),
                        ],
                      ),
                    ],
                  ),
                ),
              ),
            ),
          ),
        );
      },
    );
  }
}

class _ComposerOptionsTray extends StatelessWidget {
  const _ComposerOptionsTray({required this.controller});
  final ChatController controller;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final l10n = context.l10n;
    return Padding(
      padding: const EdgeInsets.fromLTRB(10, 6, 10, 8),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 12,
            runSpacing: 10,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              DsSegmentedBar<String>(
                selected: controller.searchMode,
                onChanged: controller.setSearchMode,
                items: [
                  (value: 'no_search', label: l10n.chatSearchOff, icon: null),
                  (value: 'search', label: l10n.chatSearchStandard, icon: Icons.public_rounded),
                  (value: 'full_search', label: l10n.chatSearchFull, icon: Icons.travel_explore_rounded),
                ],
              ),
              DsSegmentedBar<String>(
                selected: controller.historyMode,
                onChanged: controller.setHistoryMode,
                items: [
                  (value: 'eco', label: l10n.chatHistoryEco, icon: null),
                  (value: 'auto', label: l10n.chatHistoryAuto, icon: null),
                  (value: 'full', label: l10n.chatHistoryFull, icon: null),
                  (value: 'none', label: l10n.chatHistoryNone, icon: null),
                ],
              ),
            ],
          ),
          const SizedBox(height: 10),
          Row(
            children: [
              DsSwitch(
                value: controller.enableBuiltinTools,
                label: l10n.chatToolsLabel,
                onChanged: controller.setEnableBuiltinTools,
              ),
              const SizedBox(width: 18),
              Text(
                '${l10n.chatTemperatureLabel} ${controller.temperature.toStringAsFixed(1)}',
                style: spec.tabular(
                  TextStyle(color: spec.subtextColor, fontSize: 12),
                ),
              ),
              Expanded(
                child: Slider(
                  value: controller.temperature,
                  min: 0.0,
                  max: 2.0,
                  divisions: 20,
                  activeColor: spec.accentColor,
                  onChanged: controller.setTemperature,
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }
}
