import 'package:cupertino_ui/cupertino_ui.dart' show GlobalCupertinoLocalizations;
import 'package:flutter_localizations/flutter_localizations.dart'
    show GlobalWidgetsLocalizations;
import 'package:material_ui/material_ui.dart';

import '../core/auth/session_controller.dart';
import '../core/commands/command_registry.dart';
import '../core/l10n/dynamic_app_localizations.dart';
import '../core/l10n/locale_controller.dart';
import '../core/mods/mod_host_controller.dart';
import '../core/network/ratatosk_api_client.dart';
import '../design_system/design_system.dart';
import '../features/chat/controllers/chat_controller.dart';
import '../features/chat/controllers/model_preferences_controller.dart';
import 'app_shell.dart';

/// Root Ratatosk application wiring the 3-level architecture cleanly.
class RatatoskApp extends StatefulWidget {
  const RatatoskApp({
    super.key,
    required this.themeController,
    required this.localeController,
    required this.easterEggs,
    this.dockController,
    this.commandRegistry,
    this.apiClient,
    this.sessionController,
    this.chatController,
    this.modelPreferencesController,
    this.autoRestoreSession = false,
    this.persistModelPreferencesToDisk = false,
  });

  final ThemeController themeController;
  final LocaleController localeController;
  final EasterEggRegistry easterEggs;
  final WorkspaceDockController? dockController;
  final CommandRegistry? commandRegistry;
  final RatatoskApiClient? apiClient;
  final SessionController? sessionController;
  final ChatController? chatController;
  final ModelPreferencesController? modelPreferencesController;
  final bool autoRestoreSession;
  final bool persistModelPreferencesToDisk;

  @override
  State<RatatoskApp> createState() => _RatatoskAppState();
}

class _RatatoskAppState extends State<RatatoskApp> {
  late final WorkspaceDockController _dockController;
  late final CommandRegistry _commandRegistry;
  late final RatatoskApiClient _apiClient;
  late final SessionController _sessionController;
  late final ModelPreferencesController _modelPreferencesController;
  late final ChatController _chatController;
  late final ModHostController _modHostController;

  bool _ownsDock = false;
  bool _ownsCommands = false;
  bool _ownsApi = false;
  bool _ownsSession = false;
  bool _ownsModelPrefs = false;
  bool _ownsChat = false;

  @override
  void initState() {
    super.initState();
    if (widget.dockController != null) {
      _dockController = widget.dockController!;
    } else {
      _dockController = WorkspaceDockController(initialPaneIds: const ['chat']);
      _ownsDock = true;
    }
    if (widget.commandRegistry != null) {
      _commandRegistry = widget.commandRegistry!;
    } else {
      _commandRegistry = CommandRegistry();
      _ownsCommands = true;
    }
    if (widget.sessionController != null) {
      _sessionController = widget.sessionController!;
      _apiClient = _sessionController.api;
    } else {
      if (widget.apiClient != null) {
        _apiClient = widget.apiClient!;
      } else {
        _apiClient = RatatoskApiClient();
        _ownsApi = true;
      }
      _sessionController = SessionController(apiClient: _apiClient);
      _ownsSession = true;
    }
    if (widget.modelPreferencesController != null) {
      _modelPreferencesController = widget.modelPreferencesController!;
    } else {
      _modelPreferencesController = ModelPreferencesController(
        session: _sessionController,
        persistToDisk: widget.persistModelPreferencesToDisk,
      );
      _ownsModelPrefs = true;
      _modelPreferencesController.load();
    }
    if (widget.chatController != null) {
      _chatController = widget.chatController!;
    } else {
      _chatController = ChatController(
        session: _sessionController,
        modelPreferences: _modelPreferencesController,
        commandRegistry: _commandRegistry,
      );
      _ownsChat = true;
    }
    _modHostController = ModHostController(apiClient: _apiClient);
    if (widget.autoRestoreSession) {
      _sessionController.restore();
    }
  }

  @override
  void dispose() {
    _modHostController.dispose();
    if (_ownsChat) _chatController.dispose();
    if (_ownsModelPrefs) _modelPreferencesController.dispose();
    if (_ownsSession) _sessionController.dispose();
    if (_ownsDock) _dockController.dispose();
    if (_ownsCommands) _commandRegistry.dispose();
    if (_ownsApi) _apiClient.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: Listenable.merge([
        widget.themeController,
        widget.localeController,
      ]),
      builder: (context, _) {
        final spec = widget.themeController.activeTheme;
        final matLocale = widget.localeController.materialLocale;
        return MaterialApp(
          title: 'Ratatosk',
          debugShowCheckedModeBanner: false,
          scrollBehavior: const DsScrollBehavior(),
          theme: spec.toThemeData(),
          locale: matLocale,
          supportedLocales: [
            const Locale('en'),
            if (matLocale.languageCode != 'en') matLocale,
          ],
          localizationsDelegates: [
            DynamicAppLocalizationsDelegate(widget.localeController),
            GlobalMaterialLocalizations.delegate,
            GlobalWidgetsLocalizations.delegate,
            GlobalCupertinoLocalizations.delegate,
          ],
          builder: (context, child) {
            return Directionality(
              textDirection: widget.localeController.textDirection,
              child: child ?? const SizedBox.shrink(),
            );
          },
          home: RatatoskAppShell(
            themeController: widget.themeController,
            localeController: widget.localeController,
            commandRegistry: _commandRegistry,
            dockController: _dockController,
            easterEggs: widget.easterEggs,
            sessionController: _sessionController,
            chatController: _chatController,
            modelPreferencesController: _modelPreferencesController,
          ),
        );
      },
    );
  }
}
