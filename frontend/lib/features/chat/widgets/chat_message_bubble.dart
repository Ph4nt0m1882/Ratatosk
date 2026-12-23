import 'dart:convert';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../../../core/l10n/locale_controller.dart';
import '../../../core/network/ratatosk_api_client.dart';
import '../../../design_system/design_system.dart';
import '../../../widgets/animated_ratatosk.dart';
import '../models/chat_models.dart';
import 'markdown_message_body.dart';

/// Serene, 60fps-isolated chat bubble for user and assistant messages:
/// - Galloping mini `AnimatedRatatosk` while waiting for first token
/// - Auto-collapsing Thinking accordion (`DsSlideReveal`)
/// - Compact Tool activity pills + inline sliding Hook approval bar (zero modal!)
/// - Progressive image denoising preview + authenticated attachment thumbnails
/// - Transparent Sources chips + tabular tokens/cost footer.
class ChatMessageBubble extends StatefulWidget {
  const ChatMessageBubble({
    super.key,
    required this.message,
    required this.apiClient,
    required this.onResolveHook,
  });

  final ChatMessageItem message;
  final RatatoskApiClient apiClient;
  final void Function(PendingHookConfirmation, bool approved) onResolveHook;

  @override
  State<ChatMessageBubble> createState() => _ChatMessageBubbleState();
}

class _ChatMessageBubbleState extends State<ChatMessageBubble> {
  bool? _thinkingExpandedOverride;
  int? _expandedToolIndex;

  @override
  Widget build(BuildContext context) {
    final msg = widget.message;
    if (msg.isUser) return _buildUserBubble(context, msg);
    return _buildAssistantBubble(context, msg);
  }

  Widget _buildUserBubble(BuildContext context, ChatMessageItem msg) {
    final spec = context.ds;
    return Align(
      alignment: Alignment.centerRight,
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 620),
        child: DsSurface(
          radius: 18,
          elevated: false,
          padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 11),
          borderColor: spec.accentColor.withValues(alpha: 0.42),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.end,
            children: [
              if (msg.attachments.isNotEmpty) ...[
                Wrap(
                  spacing: 6,
                  runSpacing: 6,
                  alignment: WrapAlignment.end,
                  children: msg.attachments
                      .map((a) => _AttachmentChip(att: a, api: widget.apiClient))
                      .toList(),
                ),
                const SizedBox(height: 8),
              ],
              ValueListenableBuilder<String>(
                valueListenable: msg.textNotifier,
                builder: (_, text, _) => SelectableText(
                  text,
                  style: TextStyle(
                    color: spec.textColor,
                    fontSize: 14,
                    height: 1.48,
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildAssistantBubble(BuildContext context, ChatMessageItem msg) {
    final spec = context.ds;
    final l10n = context.l10n;

    return Align(
      alignment: Alignment.centerLeft,
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 780),
        child: RepaintBoundary(
          child: DsSurface(
            radius: 20,
            elevated: false,
            padding: const EdgeInsets.fromLTRB(16, 13, 16, 12),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                // 1. Auto-collapsing Thinking accordion
                ValueListenableBuilder<String>(
                  valueListenable: msg.thinkingNotifier,
                  builder: (_, thoughts, _) {
                    if (thoughts.trim().isEmpty) return const SizedBox.shrink();
                    final stillThinkingOnly = msg.isStreaming &&
                        msg.thinkingDuration == null &&
                        msg.textNotifier.value.isEmpty;
                    final expanded =
                        _thinkingExpandedOverride ?? stillThinkingOnly;
                    final secs = msg.thinkingDuration != null
                        ? '${(msg.thinkingDuration!.inMilliseconds / 1000).toStringAsFixed(1)} s'
                        : null;
                    return Padding(
                      padding: const EdgeInsets.only(bottom: 10),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          GestureDetector(
                            onTap: () => setState(
                              () => _thinkingExpandedOverride = !expanded,
                            ),
                            child: MouseRegion(
                              cursor: SystemMouseCursors.click,
                              child: DsStatusPill(
                                icon: expanded
                                    ? Icons.expand_less_rounded
                                    : Icons.psychology_outlined,
                                label: secs != null
                                    ? '${l10n.chatThinkingDone} · $secs'
                                    : (stillThinkingOnly
                                          ? l10n.chatThinkingLive
                                          : l10n.chatThinkingDone),
                                tabular: true,
                              ),
                            ),
                          ),
                          DsSlideReveal(
                            visible: expanded,
                            fromTop: true,
                            child: Container(
                              margin: const EdgeInsets.only(top: 8),
                              padding: const EdgeInsets.all(11),
                              decoration: BoxDecoration(
                                color: spec.backgroundColor.withValues(alpha: 0.45),
                                borderRadius: BorderRadius.circular(12),
                                border: Border.all(color: spec.borderColor),
                              ),
                              child: SelectableText(
                                thoughts,
                                style: TextStyle(
                                  color: spec.subtextColor,
                                  fontSize: 12.5,
                                  height: 1.45,
                                ),
                              ),
                            ),
                          ),
                        ],
                      ),
                    );
                  },
                ),

                // 2. Compact Tool Calls strip
                if (msg.tools.isNotEmpty) ...[
                  Wrap(
                    spacing: 6,
                    runSpacing: 6,
                    children: [
                      for (var i = 0; i < msg.tools.length; i++)
                        GestureDetector(
                          onTap: () => setState(
                            () => _expandedToolIndex =
                                _expandedToolIndex == i ? null : i,
                          ),
                          child: MouseRegion(
                            cursor: SystemMouseCursors.click,
                            child: DsStatusPill(
                              icon: msg.tools[i].blocked
                                  ? Icons.block_rounded
                                  : (msg.tools[i].completed
                                        ? Icons.check_circle_outline_rounded
                                        : Icons.build_circle_outlined),
                              color: msg.tools[i].blocked
                                  ? spec.dangerColor
                                  : (msg.tools[i].completed
                                        ? spec.successColor
                                        : spec.warningColor),
                              label: msg.tools[i].name,
                            ),
                          ),
                        ),
                    ],
                  ),
                  if (_expandedToolIndex != null &&
                      _expandedToolIndex! < msg.tools.length)
                    DsSlideReveal(
                      visible: true,
                      fromTop: true,
                      child: Container(
                        width: double.infinity,
                        margin: const EdgeInsets.only(top: 8),
                        padding: const EdgeInsets.all(10),
                        decoration: BoxDecoration(
                          color: spec.backgroundColor.withValues(alpha: 0.5),
                          borderRadius: BorderRadius.circular(11),
                          border: Border.all(color: spec.borderColor),
                        ),
                        child: SelectableText(
                          const JsonEncoder.withIndent('  ').convert({
                            'args': msg.tools[_expandedToolIndex!].args,
                            if (msg.tools[_expandedToolIndex!].result != null)
                              'result': msg.tools[_expandedToolIndex!].result,
                            if (msg.tools[_expandedToolIndex!].hookMessage != null)
                              'hook': msg.tools[_expandedToolIndex!].hookMessage,
                          }),
                          style: TextStyle(
                            color: spec.subtextColor,
                            fontFamily: 'monospace',
                            fontSize: 11.5,
                          ),
                        ),
                      ),
                    ),
                  const SizedBox(height: 10),
                ],

                // 3. Inline Sliding Hook Guardrail Confirmations (zero modal!)
                for (final conf in msg.confirmations)
                  Padding(
                    padding: const EdgeInsets.only(bottom: 10),
                    child: _HookConfirmationCard(
                      confirmation: conf,
                      onResolve: (approved) =>
                          widget.onResolveHook(conf, approved),
                    ),
                  ),

                // 4. Progressive Image Denoising Preview
                if (msg.imageProgress != null) ...[
                  _ImageProgressCard(progress: msg.imageProgress!),
                  const SizedBox(height: 10),
                ],

                // 5. Generated & Received Attachments
                if (msg.attachments.isNotEmpty) ...[
                  Wrap(
                    spacing: 10,
                    runSpacing: 10,
                    children: msg.attachments
                        .map((a) => _AttachmentChip(att: a, api: widget.apiClient))
                        .toList(),
                  ),
                  const SizedBox(height: 10),
                ],

                // 6. Streaming or Final Markdown Answer (isolated ValueListenableBuilder!)
                ValueListenableBuilder<String>(
                  valueListenable: msg.textNotifier,
                  builder: (context, text, _) {
                    if (text.isEmpty && msg.isStreaming && msg.errorText == null) {
                      return Row(
                        children: [
                          const AnimatedRatatosk(
                            size: 34,
                            running: true,
                            showShadow: false,
                          ),
                          const SizedBox(width: 10),
                          Text(
                            l10n.chatGenerating,
                            style: TextStyle(
                              color: spec.subtextColor,
                              fontSize: 13,
                            ),
                          ),
                        ],
                      );
                    }
                    if (text.isEmpty) return const SizedBox.shrink();
                    return MarkdownMessageBody(
                      markdown: text,
                      copyLabel: l10n.chatCopy,
                      copiedLabel: l10n.chatCopied,
                    );
                  },
                ),

                // 7. Inline Error Alert
                if (msg.errorText != null) ...[
                  const SizedBox(height: 8),
                  Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 11,
                      vertical: 8,
                    ),
                    decoration: BoxDecoration(
                      color: spec.dangerColor.withValues(alpha: 0.12),
                      borderRadius: BorderRadius.circular(10),
                      border: Border.all(
                        color: spec.dangerColor.withValues(alpha: 0.45),
                      ),
                    ),
                    child: Row(
                      children: [
                        Icon(
                          Icons.error_outline_rounded,
                          size: 16,
                          color: spec.dangerColor,
                        ),
                        const SizedBox(width: 8),
                        Expanded(
                          child: Text(
                            msg.errorText!,
                            style: TextStyle(
                              color: spec.dangerColor,
                              fontSize: 12.5,
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
                ],

                // 8. Transparent Sources Strip
                if (msg.sources.isNotEmpty) ...[
                  const SizedBox(height: 10),
                  Wrap(
                    spacing: 6,
                    runSpacing: 6,
                    children: msg.sources.map((s) {
                      final icon = switch (s.kind) {
                        'document' => Icons.description_outlined,
                        'attachment' => Icons.attach_file_rounded,
                        _ => Icons.public_rounded,
                      };
                      final scoreStr = s.score != null
                          ? ' (${(s.score! * 100).round()}%)'
                          : '';
                      return DsStatusPill(
                        icon: icon,
                        label: '${s.title}$scoreStr',
                        tabular: true,
                      );
                    }).toList(),
                  ),
                ],

                // 9. Transparent Model / Tokens / Cost Tabular Footer + Inline Copy
                if (!msg.isStreaming && msg.textNotifier.value.isNotEmpty) ...[
                  const SizedBox(height: 10),
                  Row(
                    children: [
                      if (msg.model.isNotEmpty)
                        Flexible(
                          child: Text(
                            msg.model.split('/').last,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              color: spec.subtextColor,
                              fontSize: 11,
                              fontWeight: FontWeight.w600,
                            ),
                          ),
                        ),
                      if (msg.usage != null) ...[
                        const SizedBox(width: 10),
                        Text(
                          '${msg.usage!.inputTokens}→${msg.usage!.outputTokens} tok · ${formatCurrencyCost(msg.usage!.cost, msg.usage!.currency)}',
                          style: spec.tabular(
                            TextStyle(color: spec.subtextColor, fontSize: 11),
                          ),
                        ),
                      ],
                      const Spacer(),
                      DsButton(
                        label: l10n.chatCopy,
                        feedbackLabel: l10n.chatCopied,
                        icon: Icons.copy_rounded,
                        variant: DsButtonVariant.ghost,
                        compact: true,
                        onPressed: () => Clipboard.setData(
                          ClipboardData(text: msg.textNotifier.value),
                        ),
                      ),
                    ],
                  ),
                ],
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _HookConfirmationCard extends StatelessWidget {
  const _HookConfirmationCard({
    required this.confirmation,
    required this.onResolve,
  });

  final PendingHookConfirmation confirmation;
  final ValueChanged<bool> onResolve;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final l10n = context.l10n;
    final resolved = confirmation.resolved;

    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: spec.warningColor.withValues(alpha: 0.1),
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: spec.warningColor.withValues(alpha: 0.55)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(Icons.shield_outlined, size: 16, color: spec.warningColor),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  '${confirmation.hookName} · ${confirmation.toolName}',
                  style: TextStyle(
                    color: spec.textColor,
                    fontSize: 12.5,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
            ],
          ),
          if (confirmation.message.isNotEmpty) ...[
            const SizedBox(height: 4),
            Text(
              confirmation.message,
              style: TextStyle(color: spec.subtextColor, fontSize: 12),
            ),
          ],
          const SizedBox(height: 9),
          if (resolved != null)
            DsStatusPill(
              icon: resolved ? Icons.check_rounded : Icons.close_rounded,
              color: resolved ? spec.successColor : spec.dangerColor,
              label: resolved ? l10n.chatHookApproved : l10n.chatHookDenied,
            )
          else
            Row(
              children: [
                DsButton(
                  label: l10n.chatHookApprove,
                  icon: Icons.check_rounded,
                  variant: DsButtonVariant.primary,
                  compact: true,
                  loading: confirmation.resolving,
                  onPressed: () => onResolve(true),
                ),
                const SizedBox(width: 8),
                DsButton(
                  label: l10n.chatHookDeny,
                  icon: Icons.close_rounded,
                  variant: DsButtonVariant.danger,
                  compact: true,
                  loading: confirmation.resolving,
                  onPressed: () => onResolve(false),
                ),
              ],
            ),
        ],
      ),
    );
  }
}

class _ImageProgressCard extends StatelessWidget {
  const _ImageProgressCard({required this.progress});
  final ChatImageProgress progress;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    Uint8List? bytes;
    if (progress.previewBase64 != null && progress.previewBase64!.isNotEmpty) {
      try {
        bytes = base64Decode(progress.previewBase64!);
      } catch (_) {}
    }

    return Container(
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: spec.backgroundColor.withValues(alpha: 0.45),
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: spec.borderColor),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (bytes != null) ...[
            ClipRRect(
              borderRadius: BorderRadius.circular(10),
              child: Image.memory(
                bytes,
                height: 220,
                fit: BoxFit.contain,
                gaplessPlayback: true,
              ),
            ),
            const SizedBox(height: 8),
          ],
          Row(
            children: [
              Expanded(
                child: ClipRRect(
                  borderRadius: BorderRadius.circular(99),
                  child: LinearProgressIndicator(
                    value: progress.progress.clamp(0.0, 1.0),
                    minHeight: 5,
                    backgroundColor: spec.borderColor,
                    color: spec.accentColor,
                  ),
                ),
              ),
              const SizedBox(width: 10),
              Text(
                '${progress.step}/${progress.totalSteps}',
                style: spec.tabular(
                  TextStyle(color: spec.subtextColor, fontSize: 11.5),
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

class _AttachmentChip extends StatefulWidget {
  const _AttachmentChip({required this.att, required this.api});

  final ChatAttachmentItem att;
  final RatatoskApiClient api;

  @override
  State<_AttachmentChip> createState() => _AttachmentChipState();
}

class _AttachmentChipState extends State<_AttachmentChip> {
  Future<Uint8List>? _previewFuture;

  @override
  void initState() {
    super.initState();
    if (widget.att.isImage && widget.att.id.isNotEmpty) {
      _previewFuture = widget.api.getBytes(
        '/db/attachments/preview',
        query: {'attachment_id': widget.att.id},
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    if (_previewFuture != null) {
      return FutureBuilder<Uint8List>(
        future: _previewFuture,
        builder: (context, snap) {
          if (snap.hasData) {
            return ClipRRect(
              borderRadius: BorderRadius.circular(12),
              child: Image.memory(
                snap.data!,
                height: 180,
                fit: BoxFit.cover,
              ),
            );
          }
          return DsStatusPill(
            icon: Icons.image_outlined,
            label: widget.att.filename,
          );
        },
      );
    }
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
      decoration: BoxDecoration(
        color: spec.headerColor.withValues(alpha: 0.65),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: spec.borderColor),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(Icons.attach_file_rounded, size: 14, color: spec.accentColor),
          const SizedBox(width: 6),
          Text(
            widget.att.filename,
            style: TextStyle(color: spec.textColor, fontSize: 12),
          ),
        ],
      ),
    );
  }
}
