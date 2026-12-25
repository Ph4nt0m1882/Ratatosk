import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../core/auth/session_controller.dart';
import '../core/commands/command_palette_drawer.dart';
import '../core/commands/command_registry.dart';
import '../core/l10n/language_picker_panel.dart';
import '../core/l10n/locale_controller.dart';
import '../design_system/design_system.dart';
import '../features/chat/controllers/chat_controller.dart';
import '../features/chat/controllers/model_preferences_controller.dart';
import '../features/chat/views/chat_workspace_view.dart';
import '../features/home/views/welcome_hub_view.dart';
import '../features/home/widgets/book_emblem.dart';
import '../features/home/widgets/brush_emblem.dart';
import '../features/home/widgets/globe_data.dart';
import '../features/home/widgets/globe_emblem.dart';
import '../features/settings/views/settings_hub_view.dart';
import 'widgets/conversation_notebook_sidebar.dart';
import 'widgets/shell_bars.dart';

/// Calm, breathing Ratatosk Shell:
/// - Collapsible Conversation Notebook sidebar (only chats + warm user capsule with Settings)
/// - Centered Welcome Hub with the 4 integrated Universe Concept cards (Draw, Explore, Learn/RAG, Play/Mods)
/// - Settings Hub expanding organically from the Settings button + low-poly D-pad portal dive into Play.
class RatatoskAppShell extends StatefulWidget {
  const RatatoskAppShell({
    super.key,
    required this.themeController,
    required this.localeController,
    required this.commandRegistry,
    required this.dockController,
    required this.easterEggs,
    required this.sessionController,
    required this.chatController,
    required this.modelPreferencesController,
  });

  final ThemeController themeController;
  final LocaleController localeController;
  final CommandRegistry commandRegistry;
  final WorkspaceDockController dockController;
  final EasterEggRegistry easterEggs;
  final SessionController sessionController;
  final ChatController chatController;
  final ModelPreferencesController modelPreferencesController;

  @override
  State<RatatoskAppShell> createState() => _RatatoskAppShellState();
}

class _RatatoskAppShellState extends State<RatatoskAppShell>
    with TickerProviderStateMixin {
  final GlobalKey _stageKey = GlobalKey();
  final GlobalKey _workspaceBoxKey = GlobalKey();
  final GlobalKey _sidebarSettingsKey = GlobalKey();
  final GlobalKey _topBarSettingsKey = GlobalKey();
  final GlobalKey _playEmblemKey = GlobalKey();
  final GlobalKey _exploreEmblemKey = GlobalKey();
  final GlobalKey _learnEmblemKey = GlobalKey();
  final GlobalKey _drawEmblemKey = GlobalKey();

  late final AnimationController _settingsAnim = AnimationController(
    vsync: this,
    duration: DsMotion.reveal,
  );
  late final AnimationController _portalAnim = AnimationController(
    vsync: this,
    duration: const Duration(milliseconds: 680),
  );

  bool _sidebarOpen = true;
  bool _paletteOpen = false;
  bool _languagePickerOpen = false;
  bool _settingsOpen = false;
  bool _commandsRegistered = false;
  SettingsCategory _settingsInitialCategory = SettingsCategory.appearance;

  UniverseConceptSpec? _portalConcept;
  Rect? _portalOriginRect;
  Rect? _portalWorkspaceRect;
  DsVectorAnimData? _portalVectorData;

  @override
  void dispose() {
    _settingsAnim.dispose();
    _portalAnim.dispose();
    super.dispose();
  }

  List<UniverseConceptSpec> _concepts(BuildContext context) {
    final l10n = context.l10n;
    return [
      UniverseConceptSpec(
        id: 'draw',
        icon: Icons.brush_rounded,
        accentColor: const Color(0xFFF59E0B),
        title: l10n.hubDrawTitle,
        subtitle: l10n.hubDrawSubtitle,
        emblemKind: UniverseEmblemKind.brush,
        emblemKey: _drawEmblemKey,
      ),
      UniverseConceptSpec(
        id: 'explore',
        icon: Icons.public_rounded,
        accentColor: const Color(0xFF0EA5E9),
        title: l10n.hubExploreTitle,
        subtitle: l10n.hubExploreSubtitle,
        emblemKind: UniverseEmblemKind.globe,
        emblemKey: _exploreEmblemKey,
      ),
      UniverseConceptSpec(
        id: 'learn',
        icon: Icons.menu_book_rounded,
        accentColor: const Color(0xFF10B981),
        title: l10n.hubLearnTitle,
        subtitle: l10n.hubLearnSubtitle,
        emblemKind: UniverseEmblemKind.book,
        emblemKey: _learnEmblemKey,
      ),
      UniverseConceptSpec(
        id: 'play',
        icon: Icons.sports_esports_rounded,
        accentColor: const Color(0xFF8B5CF6),
        title: l10n.hubPlayTitle,
        subtitle: l10n.hubPlaySubtitle,
        vectorAsset: 'assets/icones/universes/gamepad_idle.avsvg.json',
        emblemKind: UniverseEmblemKind.gamepad,
        emblemKey: _playEmblemKey,
      ),
    ];
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (!_commandsRegistered) {
      _commandsRegistered = true;
      _registerCoreCommands(context);
    }
  }

  Rect? _measureInStage(GlobalKey? key) {
    if (key == null) return null;
    final stageBox = _stageKey.currentContext?.findRenderObject() as RenderBox?;
    final box = key.currentContext?.findRenderObject() as RenderBox?;
    if (stageBox == null ||
        !stageBox.hasSize ||
        box == null ||
        !box.attached ||
        !box.hasSize) {
      return null;
    }
    return box.localToGlobal(Offset.zero, ancestor: stageBox) & box.size;
  }

  Future<void> _startPortalDive(UniverseConceptSpec concept) async {
    if (_portalConcept != null) return;
    final origin = _measureInStage(concept.emblemKey);
    final wsRect = _measureInStage(_workspaceBoxKey);

    if (origin == null || wsRect == null) {
      widget.dockController.openPane(concept.id);
      return;
    }

    DsVectorAnimData? vecData;
    if (concept.emblemKind == UniverseEmblemKind.gamepad) {
      final asset = concept.vectorAsset;
      vecData = asset != null ? DsVectorAnimData.peekCached(asset) : null;
      if (vecData == null) {
        widget.dockController.openPane(concept.id);
        return;
      }
    }

    _portalAnim.duration = concept.emblemKind == UniverseEmblemKind.brush
        ? const Duration(milliseconds: 920)
        : const Duration(milliseconds: 680);

    setState(() {
      _portalConcept = concept;
      _portalOriginRect = origin;
      _portalWorkspaceRect = wsRect;
      _portalVectorData = vecData;
    });

    await _portalAnim.forward(from: 0.0);
    if (!mounted) return;
    widget.dockController.openPane(concept.id);
    setState(() {
      _portalConcept = null;
      _portalOriginRect = null;
      _portalWorkspaceRect = null;
      _portalVectorData = null;
    });
    _portalAnim.reset();
  }

  Path _buildAfricaPortalPath(Size emblemSize) {
    final center = Offset(emblemSize.width * 0.5, emblemSize.height * 0.5);
    final outerRadius = emblemSize.shortestSide * 0.44;
    final innerRadius = outerRadius * (1.0 - 0.145 * 0.45);
    final raw = GlobeWorldData.buildContinentPath(
      GlobeWorldData.diveContinent,
      centerLonDeg: GlobeWorldData.diveTargetLonDeg,
      centerLatDeg: GlobeWorldData.diveTargetLatDeg,
      center: center,
      radius: innerRadius * 1.02,
    );
    if (raw == null) {
      return Path()
        ..addOval(Rect.fromCircle(center: center, radius: innerRadius * 0.35));
    }
    final tilt = Matrix4.identity()
      ..translateByDouble(center.dx, center.dy, 0.0, 1.0)
      ..rotateZ(GlobeWorldData.axialTiltRad)
      ..translateByDouble(-center.dx, -center.dy, 0.0, 1.0);
    return raw.transform(tilt.storage);
  }

  void _openSettings([SettingsCategory cat = SettingsCategory.appearance]) {
    setState(() {
      _settingsInitialCategory = cat;
      _settingsOpen = true;
    });
  }

  void _closeSettings() {
    if (!_settingsOpen) return;
    setState(() => _settingsOpen = false);
  }

  void _toggleSettings() {
    if (_settingsOpen) {
      _closeSettings();
    } else {
      _openSettings(_settingsInitialCategory);
    }
  }

  void _openPaneFromCommand(String id, {bool split = false}) {
    _closeSettings();
    widget.dockController.openPane(id, split: split);
  }

  void _registerCoreCommands(BuildContext context) {
    final l10n = context.l10n;
    final concepts = _concepts(context);
    final themeIds = [for (final t in widget.themeController.allThemes) t.id];
    widget.commandRegistry.registerAll([
      AppCommand(
        id: 'chat.new',
        title: l10n.sidebarNewChat,
        category: l10n.catNavigation,
        icon: Icons.add_comment_outlined,
        visibility: CommandVisibility.exposed,
        aiDescription:
            'Open a brand-new blank conversation in the Ratatosk chat workspace.',
        handler: (_) {
          _openPaneFromCommand('chat');
          if (widget.chatController.isStreaming) {
            widget.chatController.scheduleNewConversationAfterStream();
            return {'ok': true, 'status': 'scheduled_after_reply'};
          }
          widget.chatController.startNewConversation();
          return {'ok': true, 'status': 'started'};
        },
      ),
      AppCommand(
        id: 'nav.chat',
        title: l10n.navChat,
        category: l10n.catNavigation,
        icon: Icons.auto_awesome_rounded,
        visibility: CommandVisibility.exposed,
        aiDescription: 'Switch the main workspace pane to the Chat view.',
        handler: (_) {
          _openPaneFromCommand('chat');
          return {'ok': true, 'pane': 'chat'};
        },
      ),
      for (final c in concepts)
        AppCommand(
          id: 'nav.${c.id}',
          title: c.title,
          subtitle: c.subtitle,
          category: l10n.catNavigation,
          icon: c.icon,
          visibility: CommandVisibility.exposed,
          aiDescription: 'Open the "${c.title}" (${c.id}) universe pane.',
          handler: (_) {
            _openPaneFromCommand(c.id);
            return {'ok': true, 'pane': c.id};
          },
        ),
      for (final c in concepts)
        AppCommand(
          id: 'workspace.split.${c.id}',
          title: '${l10n.cmdSplitPane} ${c.title}',
          category: l10n.catWorkspace,
          icon: Icons.vertical_split_rounded,
          visibility: CommandVisibility.kornak,
          aiDescription: 'Open "${c.title}" in a split side-by-side pane.',
          handler: (_) {
            _openPaneFromCommand(c.id, split: true);
            return {'ok': true, 'pane': c.id, 'split': true};
          },
        ),
      AppCommand(
        id: 'ui.sidebar.set',
        title: 'Sidebar',
        category: l10n.catWorkspace,
        icon: Icons.view_sidebar_outlined,
        visibility: CommandVisibility.exposed,
        hiddenFromPalette: true,
        aiDescription: 'Expand or collapse the left conversations sidebar.',
        parametersSchema: const {
          'type': 'object',
          'properties': {
            'open': {
              'type': 'boolean',
              'description': 'True to show the sidebar, false to collapse it.',
            },
          },
          'required': ['open'],
        },
        handler: (args) {
          final next = args['open'] == true;
          if (mounted) setState(() => _sidebarOpen = next);
          return {'ok': true, 'sidebar_open': next};
        },
      ),
      AppCommand(
        id: 'ui.settings.open',
        title: l10n.cmdOpenSettings,
        category: l10n.catSystem,
        icon: Icons.tune_rounded,
        visibility: CommandVisibility.exposed,
        aiDescription:
            'Open the Ratatosk Settings overlay on a specific category (appearance, models, about).',
        parametersSchema: const {
          'type': 'object',
          'properties': {
            'category': {
              'type': 'string',
              'enum': ['appearance', 'models', 'about'],
              'description': 'Optional settings tab to focus.',
            },
          },
        },
        handler: (args) {
          final rawCat = args['category']?.toString().toLowerCase() ?? 'appearance';
          final cat = switch (rawCat) {
            'models' => SettingsCategory.models,
            'about' => SettingsCategory.about,
            _ => SettingsCategory.appearance,
          };
          _openSettings(cat);
          return {'ok': true, 'category': cat.name};
        },
      ),
      AppCommand(
        id: 'ui.appearance.open',
        title: l10n.cmdOpenAppearance,
        category: l10n.catAppearance,
        icon: Icons.palette_outlined,
        visibility: CommandVisibility.kornak,
        handler: (_) {
          _openSettings(SettingsCategory.appearance);
          return {'ok': true, 'category': 'appearance'};
        },
      ),
      AppCommand(
        id: 'ui.theme.list',
        title: l10n.themeStudioTitle,
        category: l10n.catAppearance,
        icon: Icons.palette_outlined,
        visibility: CommandVisibility.exposed,
        hiddenFromPalette: true,
        aiDescription:
            'List all available Ratatosk visual themes (system, accessibility, custom) and the active theme ID.',
        handler: (_) {
          final activeId = widget.themeController.activeThemeId;
          return {
            'ok': true,
            'active_theme_id': activeId,
            'themes': [
              for (final t in widget.themeController.allThemes)
                {
                  'id': t.id,
                  'name': t.name,
                  'category': t.category.name,
                  'active': t.id == activeId,
                },
            ],
          };
        },
      ),
      AppCommand(
        id: 'ui.theme.set',
        title: l10n.themeStudioTitle,
        category: l10n.catAppearance,
        icon: Icons.color_lens_outlined,
        visibility: CommandVisibility.exposed,
        hiddenFromPalette: true,
        aiDescription:
            'Change the active Ratatosk UI theme immediately. Available IDs: ${themeIds.join(', ')}.',
        parametersSchema: {
          'type': 'object',
          'properties': {
            'theme_id': {
              'type': 'string',
              'description':
                  'Exact theme ID to activate (call ui.theme.list if unsure).',
              'enum': themeIds,
            },
          },
          'required': ['theme_id'],
        },
        handler: (args) async {
          final id = args['theme_id']?.toString().trim();
          if (id == null || id.isEmpty) {
            return {'ok': false, 'error': 'theme_id is required.'};
          }
          final matched = widget.themeController.allThemes.where((t) => t.id == id);
          if (matched.isEmpty) {
            return {
              'ok': false,
              'error': 'Unknown theme "$id".',
              'available_theme_ids': [
                for (final t in widget.themeController.allThemes) t.id,
              ],
            };
          }
          await widget.themeController.selectTheme(id);
          return {
            'ok': true,
            'theme_id': id,
            'theme_name': matched.first.name,
          };
        },
      ),
      AppCommand(
        id: 'ui.locale.list',
        title: l10n.cmdToggleLanguage,
        category: l10n.catSystem,
        icon: Icons.translate_rounded,
        visibility: CommandVisibility.exposed,
        hiddenFromPalette: true,
        aiDescription:
            'List all available Ratatosk interface languages (built-in English + GitHub community language packs) and the active language code.',
        handler: (_) async {
          if (!widget.localeController.hasSyncedCatalogOnce) {
            await widget.localeController.refreshAvailableLanguages();
          }
          final active = widget.localeController.activeLanguage;
          return {
            'ok': true,
            'active_locale': active.code,
            'languages': [
              for (final lang in widget.localeController.availableLanguages)
                {
                  'code': lang.code,
                  'native_name': lang.nativeName,
                  'english_name': lang.englishName,
                  'cached': widget.localeController.isPackCached(lang.code),
                  'active': lang.code == active.code,
                },
            ],
          };
        },
      ),
      AppCommand(
        id: 'ui.locale.set',
        title: l10n.cmdToggleLanguage,
        category: l10n.catSystem,
        icon: Icons.translate_rounded,
        visibility: CommandVisibility.exposed,
        hiddenFromPalette: true,
        aiDescription:
            'Set the Ratatosk interface language explicitly by ISO language code (e.g. "en", "fr", "es", "de", "ja"). Downloads the pack from GitHub automatically if not cached; call ui.locale.list to inspect all available codes.',
        parametersSchema: const {
          'type': 'object',
          'properties': {
            'locale': {
              'type': 'string',
              'description':
                  'Target ISO 639-1 language code (e.g. "en", "fr", "es").',
            },
          },
          'required': ['locale'],
        },
        handler: (args) async {
          final code = args['locale']?.toString().trim().toLowerCase() ?? '';
          if (code.isEmpty) {
            return {'ok': false, 'error': 'locale code is required.'};
          }
          final ok = await widget.localeController.setLocaleByCode(code);
          if (!ok) {
            return {
              'ok': false,
              'error':
                  widget.localeController.lastError ??
                  'Language "$code" is unavailable.',
              'available_codes': widget.localeController.availableCodes,
            };
          }
          final active = widget.localeController.activeLanguage;
          return {
            'ok': true,
            'locale': active.code,
            'language_name': active.nativeName,
          };
        },
      ),
      AppCommand(
        id: 'ui.locale.picker.open',
        title: l10n.cmdToggleLanguage,
        category: l10n.catSystem,
        icon: Icons.translate_rounded,
        visibility: CommandVisibility.exposed,
        aiDescription: 'Open the searchable language picker panel.',
        handler: (_) {
          if (mounted) setState(() => _languagePickerOpen = true);
          return {'ok': true};
        },
      ),
      AppCommand(
        id: 'app.about.open',
        title: l10n.cmdOpenAbout,
        category: l10n.catSystem,
        icon: Icons.info_outline_rounded,
        visibility: CommandVisibility.exposed,
        aiDescription: 'Open the About & Credits panel of Ratatosk.',
        handler: (_) {
          _openSettings(SettingsCategory.about);
          return {'ok': true, 'category': 'about'};
        },
      ),
      AppCommand(
        id: 'yggdrasil',
        title: l10n.eggLoreTitle,
        category: 'Secret',
        icon: Icons.park_rounded,
        visibility: CommandVisibility.locked,
        hiddenFromPalette: true,
        handler: (_) => widget.easterEggs.trigger('egg_lore'),
      ),
    ]);
  }

  Map<String, WorkspacePaneSpec> _buildPaneRegistry(BuildContext context) {
    final l10n = context.l10n;
    final concepts = _concepts(context);
    return {
      'chat': WorkspacePaneSpec(
        id: 'chat',
        title: l10n.navChat,
        icon: Icons.chat_bubble_outline_rounded,
        closable: false,
        builder: (_) => ChatWorkspaceView(
          session: widget.sessionController,
          chatController: widget.chatController,
          concepts: concepts,
          activePortalConceptId: _portalConcept?.id,
          onOpenConcept: (id) => widget.dockController.openPane(id),
          onSplitConcept: (id) =>
              widget.dockController.openPane(id, split: true),
          onPortalDiveConcept: _startPortalDive,
          onBrandSecret: () => widget.easterEggs.trigger('egg_squirrel'),
          onOpenModelSettings: () => _openSettings(SettingsCategory.models),
        ),
      ),
      for (final c in concepts)
        c.id: WorkspacePaneSpec(
          id: c.id,
          title: c.title,
          icon: c.icon,
          builder: (_) => IntegratedConceptPane(
            concept: c,
            onBackHome: () => widget.dockController.openPane('chat'),
            onSplitChat: () =>
                widget.dockController.openPane('chat', split: true),
          ),
        ),
    };
  }

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final l10n = context.l10n;
    final panes = _buildPaneRegistry(context);
    final portalConcept = _portalConcept;

    return CallbackShortcuts(
      bindings: {
        const SingleActivator(LogicalKeyboardKey.keyK, control: true): () =>
            setState(() => _paletteOpen = !_paletteOpen),
        const SingleActivator(LogicalKeyboardKey.keyK, meta: true): () =>
            setState(() => _paletteOpen = !_paletteOpen),
        const SingleActivator(LogicalKeyboardKey.escape): () {
          if (_paletteOpen) {
            setState(() => _paletteOpen = false);
          } else if (_settingsOpen) {
            _closeSettings();
          }
        },
      },
      child: Focus(
        autofocus: true,
        child: Scaffold(
          body: WatermarkCanvas(
            child: SafeArea(
              child: LayoutBuilder(
                builder: (context, constraints) {
                  final isCompact = constraints.maxWidth < 760;
                  final showSidebar = !isCompact && _sidebarOpen;
                  final anchorKeys = showSidebar
                      ? <GlobalKey>[_sidebarSettingsKey, _topBarSettingsKey]
                      : <GlobalKey>[_topBarSettingsKey, _sidebarSettingsKey];

                  return Stack(
                    key: _stageKey,
                    fit: StackFit.expand,
                    children: [
                      Row(
                        children: [
                          AnimatedContainer(
                            duration: DsMotion.reveal,
                            curve: DsMotion.organic,
                            width: showSidebar ? 284 : 0,
                            child: ClipRect(
                              child: OverflowBox(
                                alignment: Alignment.centerLeft,
                                minWidth: 284,
                                maxWidth: 284,
                                child: Padding(
                                  padding: const EdgeInsets.fromLTRB(
                                    12,
                                    12,
                                    4,
                                    12,
                                  ),
                                  child: ConversationNotebookSidebar(
                                    session: widget.sessionController,
                                    chatController: widget.chatController,
                                    settingsButtonKey: _sidebarSettingsKey,
                                    settingsOpen: _settingsOpen,
                                    onNewChat: () {
                                      widget.chatController
                                          .startNewConversation();
                                      _openPaneFromCommand('chat');
                                    },
                                    onSelectConversation: (convId) {
                                      _closeSettings();
                                      widget.dockController.openPane('chat');
                                      widget.chatController
                                          .openConversation(convId);
                                    },
                                    onOpenSettings: _toggleSettings,
                                    onOpenAccount: () => _openSettings(
                                      SettingsCategory.accountCards,
                                    ),
                                    onBrandSecret: () => widget.easterEggs
                                        .trigger('egg_squirrel'),
                                    onCollapse: () =>
                                        setState(() => _sidebarOpen = false),
                                  ),
                                ),
                              ),
                            ),
                          ),
                          Expanded(
                            child: Column(
                              children: [
                                CalmTopBar(
                                  sidebarHidden: isCompact || !_sidebarOpen,
                                  onExpandSidebar: () =>
                                      setState(() => _sidebarOpen = true),
                                  isCompact: isCompact,
                                  dockController: widget.dockController,
                                  localeController: widget.localeController,
                                  paneRegistry: panes,
                                  settingsButtonKey: _topBarSettingsKey,
                                  settingsOpen: _settingsOpen,
                                  languagePickerOpen: _languagePickerOpen,
                                  onCloseSettings: _closeSettings,
                                  onTogglePalette: () => setState(() {
                                    _languagePickerOpen = false;
                                    _paletteOpen = !_paletteOpen;
                                  }),
                                  onToggleLanguagePicker: () => setState(() {
                                    _paletteOpen = false;
                                    _languagePickerOpen = !_languagePickerOpen;
                                  }),
                                  onOpenSettings: _toggleSettings,
                                ),
                                Expanded(
                                  child: Padding(
                                    padding: EdgeInsets.fromLTRB(
                                      isCompact ? 10 : 8,
                                      0,
                                      isCompact ? 10 : 12,
                                      12,
                                    ),
                                    child: SizedBox.expand(
                                      key: _workspaceBoxKey,
                                      child: DsRecedeLayer(
                                        animation: _settingsAnim,
                                        ignoringPointers: _settingsOpen,
                                        child: WorkspaceDockView(
                                          controller: widget.dockController,
                                          registry: panes,
                                          detachTooltip:
                                              l10n.workspaceDetachTooltip,
                                          closeTooltip:
                                              l10n.workspaceCloseTooltip,
                                          onDetachPane: (pane) => widget
                                              .dockController
                                              .markDetached(pane.id),
                                        ),
                                      ),
                                    ),
                                  ),
                                ),
                              ],
                            ),
                          ),
                        ],
                      ),

                      // D-pad Cross Portal Dive (Play) & Continent Silhouette Portal Dive (Explore)
                      if (portalConcept != null &&
                          _portalOriginRect != null &&
                          _portalWorkspaceRect != null)
                        if (portalConcept.emblemKind ==
                                UniverseEmblemKind.gamepad &&
                            _portalVectorData != null)
                          DsPortalZoomOverlay(
                            progress: _portalAnim,
                            originRect: _portalOriginRect!,
                            vectorData: _portalVectorData!,
                            palette: DsLowPolyPalette.fromAccent(
                              portalConcept.accentColor,
                              isDark: spec.isDark,
                            ),
                            destinationChild: WatermarkCanvas(
                              child: Stack(
                                fit: StackFit.expand,
                                children: [
                                  Positioned.fromRect(
                                    rect: _portalWorkspaceRect!,
                                    child: IntegratedConceptPane(
                                      concept: portalConcept,
                                      onBackHome: () => widget.dockController
                                          .openPane('chat'),
                                      onSplitChat: () => widget.dockController
                                          .openPane('chat', split: true),
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          )
                        else if (portalConcept.emblemKind ==
                            UniverseEmblemKind.globe)
                          DsSilhouettePortalOverlay(
                            progress: _portalAnim,
                            originRect: _portalOriginRect!,
                            accentColor: portalConcept.accentColor,
                            initialScale: 1.12,
                            portalPathBuilder: _buildAfricaPortalPath,
                            surroundingPainter: GlobePainter.fixed(
                              accentColor: portalConcept.accentColor,
                              centerLonDeg: GlobeWorldData.diveTargetLonDeg,
                              centerLatDeg: GlobeWorldData.diveTargetLatDeg,
                              omitContinentId: GlobeWorldData.diveContinent.id,
                            ),
                            destinationChild: WatermarkCanvas(
                              child: Stack(
                                fit: StackFit.expand,
                                children: [
                                  Positioned.fromRect(
                                    rect: _portalWorkspaceRect!,
                                    child: IntegratedConceptPane(
                                      concept: portalConcept,
                                      onBackHome: () => widget.dockController
                                          .openPane('chat'),
                                      onSplitChat: () => widget.dockController
                                          .openPane('chat', split: true),
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          )
                        else if (portalConcept.emblemKind ==
                            UniverseEmblemKind.book)
                          DsSilhouettePortalOverlay(
                            progress: _portalAnim,
                            originRect: _portalOriginRect!,
                            accentColor: portalConcept.accentColor,
                            initialScale: 1.12,
                            initialClearRadiusFactor: 0.16,
                            portalPathBuilder:
                                BookPainter.buildRightPagePortalPath,
                            surroundingPainter: BookPainter.fixed(
                              accentColor: portalConcept.accentColor,
                              pageFillColor: spec.backgroundColor,
                              omitRightPageContent: true,
                            ),
                            destinationChild: WatermarkCanvas(
                              child: Stack(
                                fit: StackFit.expand,
                                children: [
                                  Positioned.fromRect(
                                    rect: _portalWorkspaceRect!,
                                    child: IntegratedConceptPane(
                                      concept: portalConcept,
                                      onBackHome: () => widget.dockController
                                          .openPane('chat'),
                                      onSplitChat: () => widget.dockController
                                          .openPane('chat', split: true),
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          )
                        else if (portalConcept.emblemKind ==
                            UniverseEmblemKind.brush)
                          DsBrushPaintOverlay(
                            progress: _portalAnim,
                            originRect: _portalOriginRect!,
                            accentColor: portalConcept.accentColor,
                            brushBuilder: (canvas, size, color, bend) =>
                                BrushPainter.paintBrushShape(
                                  canvas,
                                  size,
                                  color: color,
                                  bristleBend: bend,
                                ),
                            destinationChild: WatermarkCanvas(
                              child: Stack(
                                fit: StackFit.expand,
                                children: [
                                  Positioned.fromRect(
                                    rect: _portalWorkspaceRect!,
                                    child: IntegratedConceptPane(
                                      concept: portalConcept,
                                      onBackHome: () => widget.dockController
                                          .openPane('chat'),
                                      onSplitChat: () => widget.dockController
                                          .openPane('chat', split: true),
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          ),

                      // Settings panel inflating organically from the active Réglages button
                      DsOriginExpandOverlay(
                        open: _settingsOpen,
                        stageKey: _stageKey,
                        anchorKeys: anchorKeys,
                        controller: _settingsAnim,
                        targetInsets: EdgeInsets.fromLTRB(
                          showSidebar ? 292 : 10,
                          54,
                          isCompact ? 10 : 12,
                          12,
                        ),
                        child: SettingsHubView(
                          themeController: widget.themeController,
                          localeController: widget.localeController,
                          easterEggs: widget.easterEggs,
                          session: widget.sessionController,
                          chatController: widget.chatController,
                          modelPreferences: widget.modelPreferencesController,
                          initialCategory: _settingsInitialCategory,
                          onClose: _closeSettings,
                        ),
                      ),

                      // Top-anchored Command Palette & Easter Egg reveal
                      Positioned(
                        left: showSidebar ? 288 : 0,
                        right: 0,
                        top: 50,
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            CommandPaletteDrawer(
                              visible: _paletteOpen,
                              registry: widget.commandRegistry,
                              onClose: () =>
                                  setState(() => _paletteOpen = false),
                              searchHint: l10n.cmdPaletteHint,
                              emptyLabel: l10n.cmdPaletteEmpty,
                            ),
                            Align(
                              alignment: Alignment.topRight,
                              child: Padding(
                                padding: const EdgeInsets.only(right: 12),
                                child: DsSlideReveal(
                                  visible: _languagePickerOpen,
                                  fromTop: true,
                                  child: _languagePickerOpen
                                      ? TapRegion(
                                          onTapOutside: (_) => setState(
                                            () => _languagePickerOpen = false,
                                          ),
                                          child: ConstrainedBox(
                                            constraints: const BoxConstraints(
                                              maxWidth: 340,
                                            ),
                                            child: LanguagePickerPanel(
                                              localeController:
                                                  widget.localeController,
                                              onSelected: () => setState(
                                                () =>
                                                    _languagePickerOpen = false,
                                              ),
                                              onClose: () => setState(
                                                () =>
                                                    _languagePickerOpen = false,
                                              ),
                                            ),
                                          ),
                                        )
                                      : const SizedBox.shrink(),
                                ),
                              ),
                            ),
                            EasterEggRevealBar(registry: widget.easterEggs),
                          ],
                        ),
                      ),
                    ],
                  );
                },
              ),
            ),
          ),
        ),
      ),
    );
  }
}
