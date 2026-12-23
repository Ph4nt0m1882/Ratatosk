import 'package:material_ui/material_ui.dart';

import '../../core/auth/session_controller.dart';
import '../../core/l10n/locale_controller.dart';
import '../../design_system/design_system.dart';
import '../../features/chat/controllers/chat_controller.dart';
import '../../features/chat/models/chat_models.dart';
import 'ratatosk_brand_mark.dart';

/// Calm Conversation Notebook sidebar:
/// Brand header + tactile "New chat" button + live conversation history + user capsule with Settings.
class ConversationNotebookSidebar extends StatelessWidget {
  const ConversationNotebookSidebar({
    super.key,
    required this.session,
    required this.chatController,
    required this.onNewChat,
    required this.onSelectConversation,
    required this.onOpenSettings,
    required this.onOpenAccount,
    required this.onBrandSecret,
    required this.onCollapse,
    this.settingsButtonKey,
    this.settingsOpen = false,
  });

  final SessionController session;
  final ChatController chatController;
  final VoidCallback onNewChat;
  final ValueChanged<String> onSelectConversation;
  final VoidCallback onOpenSettings;
  final VoidCallback onOpenAccount;
  final VoidCallback onBrandSecret;
  final VoidCallback onCollapse;
  final Key? settingsButtonKey;
  final bool settingsOpen;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final l10n = context.l10n;

    return ListenableBuilder(
      listenable: Listenable.merge([session, chatController]),
      builder: (context, _) {
        final conversations = chatController.conversations;
        final activeId = chatController.activeConversationId;
        final user = session.user;

        return DsSurface(
          padding: EdgeInsets.zero,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(16, 14, 10, 12),
                child: Row(
                  children: [
                    RatatoskBrandMark(
                      size: 21,
                      onSecretUnlocked: onBrandSecret,
                    ),
                    const SizedBox(width: 11),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            l10n.appTitle,
                            style: TextStyle(
                              color: spec.textColor,
                              fontSize: 16.5,
                              fontWeight: FontWeight.w800,
                            ),
                          ),
                          Text(
                            l10n.sidebarSubtitle,
                            style: TextStyle(
                              color: spec.subtextColor,
                              fontSize: 11.5,
                            ),
                          ),
                        ],
                      ),
                    ),
                    DsIconButton(
                      icon: Icons.chevron_left_rounded,
                      tooltip: l10n.sidebarCollapseTooltip,
                      onPressed: onCollapse,
                    ),
                  ],
                ),
              ),
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 14),
                child: DsButton(
                  label: l10n.sidebarNewChat,
                  icon: Icons.auto_awesome_rounded,
                  variant: DsButtonVariant.primary,
                  onPressed: onNewChat,
                ),
              ),
              const SizedBox(height: 16),
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 18),
                child: Row(
                  children: [
                    Icon(
                      Icons.forum_outlined,
                      size: 14,
                      color: spec.subtextColor,
                    ),
                    const SizedBox(width: 6),
                    Expanded(
                      child: Text(
                        l10n.sidebarMyChats,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          color: spec.subtextColor,
                          fontSize: 12,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                    ),
                    if (session.isAuthenticated)
                      DsIconButton(
                        icon: Icons.refresh_rounded,
                        size: 14,
                        onPressed: chatController.refreshConversations,
                      ),
                  ],
                ),
              ),
              Expanded(
                child: conversations.isEmpty
                    ? Center(
                        child: Padding(
                          padding: const EdgeInsets.all(20),
                          child: Text(
                            l10n.sidebarEmptyChats,
                            textAlign: TextAlign.center,
                            style: TextStyle(
                              color: spec.subtextColor,
                              fontSize: 12.5,
                              height: 1.45,
                            ),
                          ),
                        ),
                      )
                    : ListView.builder(
                        padding: const EdgeInsets.fromLTRB(10, 6, 10, 8),
                        itemCount: conversations.length,
                        itemBuilder: (context, i) {
                          final conv = conversations[i];
                          return _ConversationRow(
                            conversation: conv,
                            active: conv.id == activeId,
                            deleteLabel: l10n.themeDelete,
                            confirmDeleteLabel: l10n.themeConfirmDelete,
                            onTap: () => onSelectConversation(conv.id),
                            onDelete: () =>
                                chatController.deleteConversation(conv.id),
                          );
                        },
                      ),
              ),
              Container(
                margin: const EdgeInsets.all(12),
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
                decoration: BoxDecoration(
                  color: spec.backgroundColor.withValues(alpha: 0.52),
                  borderRadius: BorderRadius.circular(16),
                  border: Border.all(color: spec.borderColor),
                ),
                child: Row(
                  children: [
                    GestureDetector(
                      onTap: onOpenAccount,
                      child: MouseRegion(
                        cursor: SystemMouseCursors.click,
                        child: Container(
                          width: 34,
                          height: 34,
                          alignment: Alignment.center,
                          decoration: BoxDecoration(
                            color: spec.accentColor.withValues(alpha: 0.2),
                            shape: BoxShape.circle,
                          ),
                          child: Text(
                            user?.initial ?? 'R',
                            style: TextStyle(
                              color: spec.accentColor,
                              fontWeight: FontWeight.w800,
                              fontSize: 14,
                            ),
                          ),
                        ),
                      ),
                    ),
                    const SizedBox(width: 10),
                    Expanded(
                      child: GestureDetector(
                        onTap: onOpenAccount,
                        child: MouseRegion(
                          cursor: SystemMouseCursors.click,
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                user?.username ?? l10n.authDisconnectedTitle,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: TextStyle(
                                  color: spec.textColor,
                                  fontSize: 13.5,
                                  fontWeight: FontWeight.w700,
                                ),
                              ),
                              Text(
                                user == null
                                    ? l10n.authTapToSignIn
                                    : (user.isAdmin
                                          ? l10n.sidebarRoleAdmin
                                          : l10n.sidebarRoleMember),
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: TextStyle(
                                  color: user == null
                                      ? spec.accentColor
                                      : spec.subtextColor,
                                  fontSize: 11,
                                ),
                              ),
                            ],
                          ),
                        ),
                      ),
                    ),
                    DsIconButton(
                      key: settingsButtonKey,
                      icon: Icons.tune_rounded,
                      tooltip: l10n.sidebarOpenSettings,
                      active: settingsOpen,
                      color: spec.accentColor,
                      onPressed: onOpenSettings,
                    ),
                  ],
                ),
              ),
            ],
          ),
        );
      },
    );
  }
}

class _ConversationRow extends StatefulWidget {
  const _ConversationRow({
    required this.conversation,
    required this.active,
    required this.deleteLabel,
    required this.confirmDeleteLabel,
    required this.onTap,
    required this.onDelete,
  });

  final ConversationSummary conversation;
  final bool active;
  final String deleteLabel;
  final String confirmDeleteLabel;
  final VoidCallback onTap;
  final VoidCallback onDelete;

  @override
  State<_ConversationRow> createState() => _ConversationRowState();
}

class _ConversationRowState extends State<_ConversationRow> {
  bool _hovered = false;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final conv = widget.conversation;
    final highlight = widget.active || _hovered;

    return MouseRegion(
      cursor: SystemMouseCursors.click,
      onEnter: (_) => setState(() => _hovered = true),
      onExit: (_) => setState(() => _hovered = false),
      child: GestureDetector(
        onTap: widget.onTap,
        child: AnimatedContainer(
          duration: DsMotion.micro,
          margin: const EdgeInsets.symmetric(vertical: 2),
          padding: const EdgeInsets.fromLTRB(10, 8, 6, 8),
          decoration: BoxDecoration(
            color: widget.active
                ? spec.accentColor.withValues(alpha: 0.14)
                : (_hovered
                      ? spec.headerColor.withValues(alpha: 0.45)
                      : Colors.transparent),
            borderRadius: BorderRadius.circular(12),
            border: Border.all(
              color: widget.active
                  ? spec.accentColor.withValues(alpha: 0.42)
                  : Colors.transparent,
            ),
          ),
          child: Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      conv.title,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        color: highlight ? spec.textColor : spec.subtextColor,
                        fontSize: 12.8,
                        fontWeight: widget.active
                            ? FontWeight.w700
                            : FontWeight.w500,
                      ),
                    ),
                    const SizedBox(height: 2),
                    Text(
                      conv.totalCost > 0
                          ? '${conv.nbMessage} msg · ${formatCurrencyCost(conv.totalCost, conv.currency)}'
                          : '${conv.nbMessage} msg',
                      style: spec.tabular(
                        TextStyle(color: spec.subtextColor, fontSize: 10.5),
                      ),
                    ),
                  ],
                ),
              ),
              if (_hovered)
                DsInlineConfirmButton(
                  label: '',
                  confirmLabel: widget.confirmDeleteLabel,
                  onConfirmed: widget.onDelete,
                ),
            ],
          ),
        ),
      ),
    );
  }
}
