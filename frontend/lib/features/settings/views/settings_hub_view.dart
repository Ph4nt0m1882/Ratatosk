import 'package:material_ui/material_ui.dart';

import '../../../app/widgets/ratatosk_brand_mark.dart';
import '../../../core/auth/session_controller.dart';
import '../../../core/l10n/language_picker_panel.dart';
import '../../../core/l10n/locale_controller.dart';
import '../../../design_system/design_system.dart';
import '../../appearance/views/theme_studio_view.dart';
import '../../auth/widgets/inline_auth_card.dart';
import '../../chat/controllers/chat_controller.dart';
import '../../chat/controllers/model_preferences_controller.dart';
import '../widgets/model_preferences_editor.dart';

enum SettingsCategory {
  appearance,
  models,
  accountCards,
  customizations,
  modules,
  admin,
  about,
}

/// Unified Settings & Studio Hub accessed from the user capsule in the sidebar.
/// Keeps all power-user/admin/configuration tools cleanly organized out of the home screen.
class SettingsHubView extends StatefulWidget {
  const SettingsHubView({
    super.key,
    required this.themeController,
    required this.localeController,
    required this.easterEggs,
    required this.session,
    required this.chatController,
    required this.modelPreferences,
    this.initialCategory = SettingsCategory.appearance,
    this.onClose,
  });

  final ThemeController themeController;
  final LocaleController localeController;
  final EasterEggRegistry easterEggs;
  final SessionController session;
  final ChatController chatController;
  final ModelPreferencesController modelPreferences;
  final SettingsCategory initialCategory;
  final VoidCallback? onClose;

  @override
  State<SettingsHubView> createState() => _SettingsHubViewState();
}

class _SettingsHubViewState extends State<SettingsHubView> {
  late SettingsCategory _selected = widget.initialCategory;
  bool _languagePickerOpen = false;

  @override
  void didUpdateWidget(covariant SettingsHubView oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.initialCategory != widget.initialCategory) {
      _selected = widget.initialCategory;
    }
  }

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final l10n = context.l10n;

    final items = <({SettingsCategory cat, IconData icon, String label})>[
      (
        cat: SettingsCategory.appearance,
        icon: Icons.palette_outlined,
        label: l10n.settingsAppearance,
      ),
      (
        cat: SettingsCategory.models,
        icon: Icons.auto_awesome_motion_rounded,
        label: l10n.settingsModels,
      ),
      (
        cat: SettingsCategory.accountCards,
        icon: Icons.credit_card_rounded,
        label: l10n.settingsAccountCards,
      ),
      (
        cat: SettingsCategory.customizations,
        icon: Icons.auto_fix_high_rounded,
        label: l10n.settingsCustomizations,
      ),
      (
        cat: SettingsCategory.modules,
        icon: Icons.extension_outlined,
        label: l10n.settingsModules,
      ),
      (
        cat: SettingsCategory.admin,
        icon: Icons.dns_outlined,
        label: l10n.settingsAdmin,
      ),
      (
        cat: SettingsCategory.about,
        icon: Icons.info_outline_rounded,
        label: l10n.settingsAbout,
      ),
    ];

    return LayoutBuilder(
      builder: (context, constraints) {
        final wide = constraints.maxWidth >= 680;
        final content = switch (_selected) {
          SettingsCategory.appearance =>
            ThemeStudioView(themeController: widget.themeController),
          SettingsCategory.models => ModelPreferencesEditor(
              preferences: widget.modelPreferences,
              chatController: widget.chatController,
            ),
          SettingsCategory.accountCards => SingleChildScrollView(
              padding: const EdgeInsets.all(24),
              child: ListenableBuilder(
                listenable: widget.session,
                builder: (context, _) {
                  final s = widget.session;
                  if (!s.isAuthenticated) {
                    return ConstrainedBox(
                      constraints: const BoxConstraints(maxWidth: 620),
                      child: InlineAuthCard(session: s),
                    );
                  }
                  final u = s.user!;
                  return ConstrainedBox(
                    constraints: const BoxConstraints(maxWidth: 620),
                    child: DsSurface(
                      radius: 18,
                      padding: const EdgeInsets.all(18),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          DsSectionHeader(
                            title: u.username,
                            subtitle: s.serverUrl,
                            trailing: DsStatusPill(
                              icon: Icons.check_circle_outline_rounded,
                              color: spec.successColor,
                              label: l10n.authServerOnline,
                            ),
                          ),
                          const SizedBox(height: 16),
                          Row(
                            children: [
                              DsStatusPill(
                                icon: Icons.verified_user_outlined,
                                label: u.isAdmin
                                    ? l10n.sidebarRoleAdmin
                                    : l10n.sidebarRoleMember,
                              ),
                              const Spacer(),
                              DsButton(
                                label: l10n.authSignOutButton,
                                icon: Icons.logout_rounded,
                                variant: DsButtonVariant.danger,
                                compact: true,
                                onPressed: s.logout,
                              ),
                            ],
                          ),
                        ],
                      ),
                    ),
                  );
                },
              ),
            ),
          SettingsCategory.about => DsAboutPanel(
              appName: l10n.appTitle,
              version: '0.2.0',
              tagline: l10n.appTagline,
              specsHeading: l10n.aboutSpecsHeading,
              creditsHeading: l10n.aboutCreditsHeading,
              secretsLabel: l10n.aboutSecretsLabel,
              logo: RatatoskBrandMark(
                size: 28,
                onSecretUnlocked: () =>
                    widget.easterEggs.trigger('egg_squirrel'),
              ),
              easterEggs: widget.easterEggs,
              onSpecSecretTapped: () =>
                  widget.easterEggs.trigger('egg_version'),
              specs: const {
                'Architecture': '3-Level Design System + CommandRegistry (Kornak)',
                'Frontend Engine': 'Flutter 3.50 / Dart 3.14 (Custom Primitives)',
                'Backend Engine': 'FastAPI · Async SQLAlchemy · PostgreSQL / SQLite',
                'Protocols': 'SSE Streaming · OpenAI /v1/* · MCP · MLflow 3.18+',
              },
              credits: const [
                DsCreditEntry(
                  name: 'Flutter & Dart',
                  role: 'Cross-platform rendering & compilation toolkit',
                  license: 'BSD-3',
                ),
                DsCreditEntry(
                  name: 'FastAPI & Starlette',
                  role: 'High-performance async Python API backend',
                  license: 'MIT',
                ),
                DsCreditEntry(
                  name: 'SQLAlchemy & asyncpg',
                  role: 'Async relational & vector persistence layer',
                  license: 'MIT',
                ),
                DsCreditEntry(
                  name: 'Open Source Community',
                  role: 'Model Context Protocol, Agent Skills & local LLM engines',
                  license: 'Open',
                ),
              ],
            ),
          _ => Padding(
              padding: const EdgeInsets.all(24),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    items.firstWhere((e) => e.cat == _selected).label,
                    style: TextStyle(
                      color: spec.textColor,
                      fontSize: 18,
                      fontWeight: FontWeight.w800,
                    ),
                  ),
                  const SizedBox(height: 8),
                  Text(
                    l10n.placeholderLotReady,
                    style: TextStyle(color: spec.subtextColor, fontSize: 13.5),
                  ),
                ],
              ),
            ),
        };

        if (!wide) {
          return Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              SingleChildScrollView(
                scrollDirection: Axis.horizontal,
                padding: const EdgeInsets.fromLTRB(12, 12, 12, 4),
                child: Row(
                  children: [
                    if (widget.onClose != null) ...[
                      DsButton(
                        label: l10n.backToHome,
                        icon: Icons.arrow_back_rounded,
                        compact: true,
                        onPressed: widget.onClose,
                      ),
                      const SizedBox(width: 8),
                    ],
                    for (final item in items) ...[
                      Padding(
                        padding: const EdgeInsets.only(right: 6),
                        child: DsButton(
                          label: item.label,
                          icon: item.icon,
                          compact: true,
                          variant: _selected == item.cat
                              ? DsButtonVariant.primary
                              : DsButtonVariant.secondary,
                          onPressed: () => setState(() => _selected = item.cat),
                        ),
                      ),
                    ],
                  ],
                ),
              ),
              Expanded(child: content),
            ],
          );
        }

        return Row(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Container(
              width: 244,
              padding: const EdgeInsets.all(14),
              decoration: BoxDecoration(
                color: spec.headerColor.withValues(alpha: 0.42),
                border: Border(right: BorderSide(color: spec.borderColor)),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  if (widget.onClose != null) ...[
                    DsButton(
                      label: l10n.backToHome,
                      icon: Icons.arrow_back_rounded,
                      compact: true,
                      onPressed: widget.onClose,
                    ),
                    const SizedBox(height: 14),
                  ],
                  Padding(
                    padding: const EdgeInsets.symmetric(horizontal: 6),
                    child: Text(
                      l10n.settingsTitle,
                      style: TextStyle(
                        color: spec.textColor,
                        fontSize: 14,
                        fontWeight: FontWeight.w800,
                      ),
                    ),
                  ),
                  const SizedBox(height: 10),
                  Expanded(
                    child: ListView(
                      children: items.map((item) {
                        final active = item.cat == _selected;
                        return GestureDetector(
                          onTap: () => setState(() => _selected = item.cat),
                          child: MouseRegion(
                            cursor: SystemMouseCursors.click,
                            child: AnimatedContainer(
                              duration: DsMotion.micro,
                              margin: const EdgeInsets.symmetric(vertical: 2),
                              padding: const EdgeInsets.symmetric(
                                horizontal: 10,
                                vertical: 9,
                              ),
                              decoration: BoxDecoration(
                                color: active
                                    ? spec.accentColor.withValues(alpha: 0.14)
                                    : Colors.transparent,
                                borderRadius: BorderRadius.circular(11),
                                border: Border.all(
                                  color: active
                                      ? spec.accentColor.withValues(alpha: 0.4)
                                      : Colors.transparent,
                                ),
                              ),
                              child: Row(
                                children: [
                                  Icon(
                                    item.icon,
                                    size: 16,
                                    color: active
                                        ? spec.accentColor
                                        : spec.subtextColor,
                                  ),
                                  const SizedBox(width: 9),
                                  Expanded(
                                    child: Text(
                                      item.label,
                                      style: TextStyle(
                                        color: active
                                            ? spec.textColor
                                            : spec.subtextColor,
                                        fontSize: 12.5,
                                        fontWeight: active
                                            ? FontWeight.w700
                                            : FontWeight.w500,
                                      ),
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          ),
                        );
                      }).toList(),
                    ),
                  ),
                  DsSlideReveal(
                    visible: _languagePickerOpen,
                    child: _languagePickerOpen
                        ? Padding(
                            padding: const EdgeInsets.only(bottom: 8),
                            child: LanguagePickerPanel(
                              localeController: widget.localeController,
                              maxListHeight: 210,
                              onSelected: () =>
                                  setState(() => _languagePickerOpen = false),
                              onClose: () =>
                                  setState(() => _languagePickerOpen = false),
                            ),
                          )
                        : const SizedBox.shrink(),
                  ),
                  ListenableBuilder(
                    listenable: widget.localeController,
                    builder: (_, _) => DsButton(
                      label: widget.localeController.activeLanguage.nativeName,
                      icon: Icons.translate_rounded,
                      variant: _languagePickerOpen
                          ? DsButtonVariant.secondary
                          : DsButtonVariant.ghost,
                      compact: true,
                      onPressed: () => setState(
                        () => _languagePickerOpen = !_languagePickerOpen,
                      ),
                    ),
                  ),
                ],
              ),
            ),
            Expanded(child: content),
          ],
        );
      },
    );
  }
}
