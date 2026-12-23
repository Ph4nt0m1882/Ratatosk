import 'package:material_ui/material_ui.dart';

import '../../../core/auth/session_controller.dart';
import '../../../core/l10n/locale_controller.dart';
import '../../../design_system/design_system.dart';
import '../../auth/widgets/inline_auth_card.dart';
import '../../home/views/welcome_hub_view.dart';
import '../controllers/chat_controller.dart';
import '../models/chat_models.dart';
import '../widgets/chat_composer_bar.dart';
import '../widgets/chat_message_bubble.dart';

/// Unified Chat Workspace pane:
/// - Shows the calm Welcome Hub (medallion + 4 animated 120fps universe cards) when
///   no conversation is open, seamlessly transitioning into the live streaming thread
///   while keeping the bottom `ChatComposerBar` continuously anchored in place!
class ChatWorkspaceView extends StatefulWidget {
  const ChatWorkspaceView({
    super.key,
    required this.session,
    required this.chatController,
    required this.concepts,
    required this.onOpenConcept,
    required this.onSplitConcept,
    required this.onPortalDiveConcept,
    required this.onBrandSecret,
    this.onOpenModelSettings,
    this.activePortalConceptId,
  });

  final SessionController session;
  final ChatController chatController;
  final List<UniverseConceptSpec> concepts;
  final ValueChanged<String> onOpenConcept;
  final ValueChanged<String> onSplitConcept;
  final ValueChanged<UniverseConceptSpec> onPortalDiveConcept;
  final VoidCallback onBrandSecret;
  final VoidCallback? onOpenModelSettings;
  final String? activePortalConceptId;

  @override
  State<ChatWorkspaceView> createState() => _ChatWorkspaceViewState();
}

class _ChatWorkspaceViewState extends State<ChatWorkspaceView> {
  final ScrollController _scrollCtrl = ScrollController();
  final TextEditingController _titleEditCtrl = TextEditingController();
  bool _authDrawerOpen = false;
  bool _editingTitle = false;
  bool _userScrolledUp = false;
  int _lastMsgCount = 0;

  @override
  void initState() {
    super.initState();
    _scrollCtrl.addListener(_onScroll);
    widget.chatController.addListener(_onChatUpdated);
  }

  @override
  void dispose() {
    widget.chatController.removeListener(_onChatUpdated);
    _scrollCtrl.dispose();
    _titleEditCtrl.dispose();
    super.dispose();
  }

  void _onScroll() {
    if (!_scrollCtrl.hasClients) return;
    final distFromBottom =
        _scrollCtrl.position.maxScrollExtent - _scrollCtrl.offset;
    _userScrolledUp = distFromBottom > 90;
  }

  void _onChatUpdated() {
    final count = widget.chatController.messages.length;
    if (count > _lastMsgCount ||
        (widget.chatController.isStreaming && !_userScrolledUp)) {
      _lastMsgCount = count;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (_scrollCtrl.hasClients) {
          _scrollCtrl.animateTo(
            _scrollCtrl.position.maxScrollExtent,
            duration: DsMotion.micro,
            curve: DsMotion.organic,
          );
        }
      });
    } else {
      _lastMsgCount = count;
    }
  }

  void _commitTitleRename() {
    final id = widget.chatController.activeConversationId;
    if (id != null && _titleEditCtrl.text.trim().isNotEmpty) {
      widget.chatController.renameConversation(id, _titleEditCtrl.text);
    }
    setState(() => _editingTitle = false);
  }

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final l10n = context.l10n;
    final chat = widget.chatController;

    return ListenableBuilder(
      listenable: Listenable.merge([widget.session, chat]),
      builder: (context, _) {
        final authed = widget.session.isAuthenticated;

        return Column(
          children: [
            // Main center area: Welcome Hub when fresh, or Live Conversation Thread
            Expanded(
              child: !chat.isInConversation
                  ? WelcomeHubView(
                      concepts: widget.concepts,
                      activePortalConceptId: widget.activePortalConceptId,
                      onOpenConcept: widget.onOpenConcept,
                      onSplitConcept: widget.onSplitConcept,
                      onPortalDiveConcept: widget.onPortalDiveConcept,
                      onBrandSecret: widget.onBrandSecret,
                      showBuiltInComposer: false,
                    )
                  : Column(
                      children: [
                        _buildConversationHeader(context, spec, l10n, chat),
                        Expanded(
                          child: chat.isLoadingConversation
                              ? Center(
                                  child: DsLoader(label: l10n.chatLoading),
                                )
                              : ListView.separated(
                                  controller: _scrollCtrl,
                                  padding: const EdgeInsets.fromLTRB(
                                    20,
                                    12,
                                    20,
                                    20,
                                  ),
                                  itemCount: chat.messages.length,
                                  separatorBuilder: (_, _) =>
                                      const SizedBox(height: 14),
                                  itemBuilder: (context, i) {
                                    final msg = chat.messages[i];
                                    return Center(
                                      child: ConstrainedBox(
                                        constraints: const BoxConstraints(
                                          maxWidth: 780,
                                        ),
                                        child: ChatMessageBubble(
                                          key: ValueKey(msg.id),
                                          message: msg,
                                          apiClient: widget.session.api,
                                          onResolveHook: (conf, approved) =>
                                              chat.resolveHookConfirmation(
                                                conf,
                                                approved: approved,
                                              ),
                                        ),
                                      ),
                                    );
                                  },
                                ),
                        ),
                      ],
                    ),
            ),

            // Calm inline error banner (if any API error)
            DsSlideReveal(
              visible: chat.errorBanner != null,
              fromTop: false,
              child: chat.errorBanner == null
                  ? const SizedBox.shrink()
                  : Padding(
                      padding: const EdgeInsets.fromLTRB(20, 0, 20, 6),
                      child: Center(
                        child: ConstrainedBox(
                          constraints: const BoxConstraints(maxWidth: 780),
                          child: DsSurface(
                            radius: 14,
                            elevated: false,
                            padding: const EdgeInsets.symmetric(
                              horizontal: 12,
                              vertical: 8,
                            ),
                            borderColor: spec.dangerColor.withValues(alpha: 0.5),
                            child: Row(
                              children: [
                                Icon(
                                  Icons.warning_amber_rounded,
                                  size: 16,
                                  color: spec.dangerColor,
                                ),
                                const SizedBox(width: 8),
                                Expanded(
                                  child: Text(
                                    chat.errorBanner!,
                                    style: TextStyle(
                                      color: spec.dangerColor,
                                      fontSize: 12.5,
                                    ),
                                  ),
                                ),
                                DsIconButton(
                                  icon: Icons.close_rounded,
                                  size: 15,
                                  onPressed: chat.clearError,
                                ),
                              ],
                            ),
                          ),
                        ),
                      ),
                    ),
            ),

            // Inline sliding Server Sign-In panel when requested (zero modal!)
            DsSlideReveal(
              visible: !authed && _authDrawerOpen,
              fromTop: false,
              child: Padding(
                padding: const EdgeInsets.fromLTRB(20, 0, 20, 8),
                child: Center(
                  child: ConstrainedBox(
                    constraints: const BoxConstraints(maxWidth: 780),
                    child: InlineAuthCard(
                      session: widget.session,
                      onSignedIn: () => setState(() => _authDrawerOpen = false),
                      onDismiss: () => setState(() => _authDrawerOpen = false),
                    ),
                  ),
                ),
              ),
            ),

            // Shared bottom Lining Composer anchored in place
            ChatComposerBar(
              controller: chat,
              authenticated: authed,
              onRequestSignIn: () => setState(() => _authDrawerOpen = true),
              onOpenModelSettings: widget.onOpenModelSettings,
            ),
          ],
        );
      },
    );
  }

  Widget _buildConversationHeader(
    BuildContext context,
    AppThemeSpec spec,
    dynamic l10n,
    ChatController chat,
  ) {
    final title = chat.activeConversationTitle.isEmpty
        ? l10n.sidebarNewChat as String
        : chat.activeConversationTitle;

    return Padding(
      padding: const EdgeInsets.fromLTRB(20, 2, 20, 6),
      child: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 780),
          child: Row(
            children: [
              Expanded(
                child: _editingTitle
                    ? DsTextField(
                        controller: _titleEditCtrl,
                        autofocus: true,
                        onSubmitted: (_) => _commitTitleRename(),
                        suffix: DsIconButton(
                          icon: Icons.check_rounded,
                          size: 16,
                          onPressed: _commitTitleRename,
                        ),
                      )
                    : GestureDetector(
                        onTap: chat.activeConversationId == null
                            ? null
                            : () {
                                _titleEditCtrl.text = title;
                                setState(() => _editingTitle = true);
                              },
                        child: MouseRegion(
                          cursor: chat.activeConversationId != null
                              ? SystemMouseCursors.click
                              : SystemMouseCursors.basic,
                          child: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              Flexible(
                                child: Text(
                                  title,
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: TextStyle(
                                    color: spec.textColor,
                                    fontSize: 15,
                                    fontWeight: FontWeight.w800,
                                  ),
                                ),
                              ),
                              if (chat.activeConversationId != null) ...[
                                const SizedBox(width: 6),
                                Icon(
                                  Icons.edit_outlined,
                                  size: 14,
                                  color: spec.subtextColor,
                                ),
                              ],
                            ],
                          ),
                        ),
                      ),
              ),
              const SizedBox(width: 10),
              if (chat.activeConversationCost > 0)
                DsStatusPill(
                  icon: Icons.payments_outlined,
                  label: formatCurrencyCost(
                    chat.activeConversationCost,
                    chat.activeCurrency,
                  ),
                  tabular: true,
                ),
            ],
          ),
        ),
      ),
    );
  }
}
