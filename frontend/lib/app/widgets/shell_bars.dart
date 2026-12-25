import 'package:material_ui/material_ui.dart';

import '../../core/l10n/locale_controller.dart';
import '../../design_system/design_system.dart';
import '../../features/home/views/welcome_hub_view.dart';

class CalmTopBar extends StatelessWidget {
  const CalmTopBar({
    super.key,
    required this.sidebarHidden,
    required this.isCompact,
    required this.onExpandSidebar,
    required this.dockController,
    required this.localeController,
    required this.paneRegistry,
    required this.onTogglePalette,
    required this.onToggleLanguagePicker,
    required this.onOpenSettings,
    this.languagePickerOpen = false,
    this.settingsButtonKey,
    this.settingsOpen = false,
    this.onCloseSettings,
  });

  final bool sidebarHidden;
  final bool isCompact;
  final VoidCallback onExpandSidebar;
  final WorkspaceDockController dockController;
  final LocaleController localeController;
  final Map<String, WorkspacePaneSpec> paneRegistry;
  final VoidCallback onTogglePalette;
  final VoidCallback onToggleLanguagePicker;
  final VoidCallback onOpenSettings;
  final bool languagePickerOpen;
  final Key? settingsButtonKey;
  final bool settingsOpen;
  final VoidCallback? onCloseSettings;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return Padding(
      padding: const EdgeInsets.fromLTRB(8, 10, 12, 6),
      child: Row(
        children: [
          if (sidebarHidden && !isCompact) ...[
            DsIconButton(
              icon: Icons.menu_open_rounded,
              tooltip: l10n.sidebarExpandTooltip,
              onPressed: onExpandSidebar,
            ),
            const SizedBox(width: 6),
          ],
          ListenableBuilder(
            listenable: dockController,
            builder: (_, _) {
              final nonChatOnly =
                  dockController.openPaneIds.length == 1 &&
                  dockController.openPaneIds.first != 'chat';
              if (!nonChatOnly && !settingsOpen) {
                return const SizedBox.shrink();
              }
              return Padding(
                padding: const EdgeInsets.only(right: 8),
                child: DsButton(
                  label: l10n.backToHome,
                  icon: Icons.home_outlined,
                  compact: true,
                  onPressed: () {
                    onCloseSettings?.call();
                    dockController.openPane('chat');
                  },
                ),
              );
            },
          ),
          Expanded(
            child: ListenableBuilder(
              listenable: dockController,
              builder: (_, _) {
                final detached = dockController.detachedPaneIds;
                if (detached.isEmpty) return const SizedBox.shrink();
                return Wrap(
                  spacing: 6,
                  children: detached.map((id) {
                    final title = paneRegistry[id]?.title ?? id;
                    return DsButton(
                      label: '${l10n.workspaceReattach} $title',
                      icon: Icons.call_merge_rounded,
                      compact: true,
                      onPressed: () => dockController.reattachPane(id),
                    );
                  }).toList(),
                );
              },
            ),
          ),
          DsButton(
            label: 'Ctrl+K',
            icon: Icons.search_rounded,
            variant: DsButtonVariant.ghost,
            compact: true,
            onPressed: onTogglePalette,
          ),
          const SizedBox(width: 4),
          ListenableBuilder(
            listenable: localeController,
            builder: (_, _) => DsButton(
              label: localeController.activeLanguage.shortCode,
              icon: Icons.translate_rounded,
              variant: DsButtonVariant.ghost,
              compact: true,
              onPressed: onToggleLanguagePicker,
            ),
          ),
          if (sidebarHidden)
            DsIconButton(
              key: settingsButtonKey,
              icon: Icons.tune_rounded,
              tooltip: l10n.sidebarOpenSettings,
              active: settingsOpen,
              onPressed: onOpenSettings,
            ),
        ],
      ),
    );
  }
}

class IntegratedConceptPane extends StatelessWidget {
  const IntegratedConceptPane({
    super.key,
    required this.concept,
    required this.onBackHome,
    required this.onSplitChat,
  });

  final UniverseConceptSpec concept;
  final VoidCallback onBackHome;
  final VoidCallback onSplitChat;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final l10n = context.l10n;
    return SingleChildScrollView(
      padding: const EdgeInsets.all(24),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Container(
                width: 42,
                height: 42,
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  color: concept.accentColor.withValues(alpha: 0.16),
                  borderRadius: BorderRadius.circular(13),
                  border: Border.all(
                    color: concept.accentColor.withValues(alpha: 0.4),
                  ),
                ),
                child: Icon(concept.icon, size: 22, color: concept.accentColor),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      concept.title,
                      style: TextStyle(
                        color: spec.textColor,
                        fontSize: 19,
                        fontWeight: FontWeight.w800,
                      ),
                    ),
                    Text(
                      concept.subtitle,
                      style: TextStyle(color: spec.subtextColor, fontSize: 13),
                    ),
                  ],
                ),
              ),
              DsButton(
                label: '${l10n.actionOpenSplit} · ${l10n.navChat}',
                icon: Icons.vertical_split_rounded,
                compact: true,
                onPressed: onSplitChat,
              ),
            ],
          ),
          const SizedBox(height: 22),
          DsSurface(
            useHeaderFill: true,
            elevated: false,
            radius: 18,
            child: Text(
              l10n.placeholderLotReady,
              style: TextStyle(color: spec.textColor, fontSize: 13.5),
            ),
          ),
          const SizedBox(height: 16),
          DsInfoTip(
            triggerLabel: l10n.tutoHowItWorks,
            title: concept.title,
            summary: l10n.tutoSpaceSummary,
            steps: [
              l10n.tutoWorkspaceStep1,
              l10n.tutoWorkspaceStep2,
              l10n.tutoWorkspaceStep3,
            ],
            actionLabel: l10n.backToHome,
            onAction: onBackHome,
          ),
        ],
      ),
    );
  }
}

class EasterEggRevealBar extends StatelessWidget {
  const EasterEggRevealBar({super.key, required this.registry});

  final EasterEggRegistry registry;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    return ListenableBuilder(
      listenable: registry,
      builder: (_, _) {
        final egg = registry.lastTriggered;
        return DsSlideReveal(
          visible: egg != null,
          fromTop: true,
          child: egg == null
              ? const SizedBox.shrink()
              : Padding(
                  padding: const EdgeInsets.fromLTRB(12, 0, 12, 8),
                  child: DsSurface(
                    useHeaderFill: true,
                    elevated: false,
                    radius: 14,
                    padding: const EdgeInsets.symmetric(
                      horizontal: 14,
                      vertical: 8,
                    ),
                    borderColor: spec.accentColor.withValues(alpha: 0.55),
                    child: Row(
                      children: [
                        Icon(
                          Icons.auto_awesome_rounded,
                          size: 16,
                          color: spec.accentColor,
                        ),
                        const SizedBox(width: 10),
                        Expanded(
                          child: Text(
                            '${egg.title} — ${egg.message}',
                            style: TextStyle(
                              color: spec.textColor,
                              fontSize: 12.5,
                              fontWeight: FontWeight.w600,
                            ),
                          ),
                        ),
                        DsIconButton(
                          icon: Icons.close_rounded,
                          size: 15,
                          onPressed: registry.dismissBanner,
                        ),
                      ],
                    ),
                  ),
                ),
        );
      },
    );
  }
}
