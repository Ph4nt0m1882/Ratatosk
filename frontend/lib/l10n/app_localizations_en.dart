// ignore: unused_import
import 'package:intl/intl.dart' as intl;

import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for English (`en`).
class AppLocalizationsEn extends AppLocalizations {
  AppLocalizationsEn([String locale = 'en']) : super(locale);

  @override
  String get appTitle => 'Ratatosk';

  @override
  String get appTagline =>
      'Universal, open-source & self-hosted AI orchestrator';

  @override
  String get sidebarSubtitle => 'Conversation notebook';

  @override
  String get sidebarCollapseTooltip => 'Collapse sidebar';

  @override
  String get sidebarExpandTooltip => 'Show notebook';

  @override
  String get sidebarNewChat => 'New conversation';

  @override
  String get sidebarMyChats => 'My conversations';

  @override
  String get sidebarEmptyChats =>
      'No conversations yet.\nAsk anything or pick a space!';

  @override
  String get sidebarRoleAdmin => 'Guardian (Admin)';

  @override
  String get sidebarRoleMember => 'Explorer';

  @override
  String get sidebarOpenSettings => 'Settings';

  @override
  String get welcomeMorning => 'Good morning!';

  @override
  String get welcomeAfternoon => 'Good afternoon!';

  @override
  String get welcomeEvening => 'Good evening!';

  @override
  String get welcomeSubtitle =>
      'What would you like to explore, learn, build, or play today?';

  @override
  String get composerPlaceholder => 'Write a message, /command, or @rule...';

  @override
  String get hubDrawTitle => 'Imagine & Draw';

  @override
  String get hubDrawSubtitle =>
      'Dedicated visual studio to generate, retouch, and compose images & media';

  @override
  String get hubExploreTitle => 'Explore the World';

  @override
  String get hubExploreSubtitle =>
      'Interactive live world map, deep web research, and passion tracking';

  @override
  String get hubLearnTitle => 'Learn & Write';

  @override
  String get hubLearnSubtitle =>
      'NotebookLM-style studio powered by your RAG documents, courses, and notes';

  @override
  String get hubPlayTitle => 'Play with AI';

  @override
  String get hubPlaySubtitle =>
      'AI Tamagotchi, procedural mystery dungeons, puzzles, and community mods';

  @override
  String get backToHome => 'Back to home';

  @override
  String get settingsTitle => 'Settings & Studio';

  @override
  String get settingsAccountCards => 'Account, API Cards & Costs';

  @override
  String get settingsCustomizations =>
      'AI Studio (Persona, Rules, Skills, Hooks)';

  @override
  String get settingsModules => 'Modules & Connectors';

  @override
  String get settingsAppearance => 'Appearance & Accessibility';

  @override
  String get settingsAdmin => 'Server, Governance & Docker';

  @override
  String get settingsAbout => 'About & Open Source Credits';

  @override
  String get navChat => 'Home & Chat';

  @override
  String get navAppearance => 'Appearance';

  @override
  String get navAbout => 'About & Credits';

  @override
  String get cmdPaletteHint => 'Type a command or search... (Ctrl+K)';

  @override
  String get cmdPaletteEmpty => 'No matching command.';

  @override
  String get cmdToggleLanguage => 'Switch language (FR / EN / ES)';

  @override
  String get cmdOpenSettings => 'Open Settings';

  @override
  String get cmdOpenAppearance => 'Open theme studio';

  @override
  String get cmdOpenAbout => 'Open About & Credits';

  @override
  String get cmdSplitPane => 'Open side-by-side:';

  @override
  String get catNavigation => 'Spaces';

  @override
  String get catAppearance => 'Appearance';

  @override
  String get catWorkspace => 'Workspace';

  @override
  String get catSystem => 'System';

  @override
  String get workspaceDetachTooltip => 'Detach into a new window';

  @override
  String get workspaceCloseTooltip => 'Close pane';

  @override
  String get workspaceReattach => 'Reattach';

  @override
  String get themeStudioTitle => 'Appearance & Themes';

  @override
  String get themeStudioSubtitle =>
      '6 built-in themes, 4 color-vision palettes, and your custom creations.';

  @override
  String get themeSectionSystem => 'System & Lore Themes (6)';

  @override
  String get themeSectionAccessibility => 'Color-Vision Accessibility (4)';

  @override
  String get themeSectionCustom => 'Custom Themes';

  @override
  String get themeCreateCustom => 'Create custom theme';

  @override
  String get themeNameLabel => 'Theme name';

  @override
  String get themeNameHint => 'e.g. Nordic Dusk';

  @override
  String get themeDarkMode => 'Dark palette';

  @override
  String get themeAccentLabel => 'Accent color';

  @override
  String get themeBackgroundLabel => 'Background';

  @override
  String get themeSave => 'Save theme';

  @override
  String get themeSaved => 'Saved';

  @override
  String get themeDelete => 'Delete';

  @override
  String get themeConfirmDelete => 'Confirm?';

  @override
  String get themeCancel => 'Cancel';

  @override
  String get aboutSpecsHeading => 'Technical specifications';

  @override
  String get aboutCreditsHeading => 'Open Source credits & acknowledgements';

  @override
  String get aboutSecretsLabel => 'Hidden details found';

  @override
  String get tutoHowItWorks => 'How does this space work?';

  @override
  String get tutoSpaceSummary =>
      'Each card on the home screen is a full integrated workspace — not just a prompt template. You can even open it side-by-side with your chat.';

  @override
  String get tutoWorkspaceStep1 =>
      'Click a concept card to enter its dedicated interactive studio.';

  @override
  String get tutoWorkspaceStep2 =>
      'Use the split icon on a card to keep your chat open next to it.';

  @override
  String get tutoWorkspaceStep3 =>
      'Open Settings (bottom-left) anytime for themes, API cards, skills, or server setup.';

  @override
  String get placeholderLotReady =>
      'Integrated workspace scaffold ready — connecting to backend endpoints in its dedicated milestone.';

  @override
  String get actionOpenSplit => 'Split view';

  @override
  String get eggSquirrelTitle => 'Yggdrasil\'s Messenger';

  @override
  String get eggSquirrelMessage =>
      'Ratatosk sprints across the World Tree — zero dropped frames!';

  @override
  String get eggVersionTitle => 'Open Source Craft';

  @override
  String get eggVersionMessage =>
      'Built with zero generic Material bloat and full respect for your RAM.';

  @override
  String get eggLoreTitle => 'Between Eagle and Dragon';

  @override
  String get eggLoreMessage =>
      'Secret command unlocked: Yggdrasil watches over Nidhogg.';

  @override
  String get authPanelTitle => 'Connect to Ratatosk server';

  @override
  String get authServerOnline => 'Server online';

  @override
  String get authServerOffline => 'Server offline';

  @override
  String get authServerUrlLabel => 'Server URL';

  @override
  String get authTestConnection => 'Check';

  @override
  String get authUsernameLabel => 'Username';

  @override
  String get authPasswordLabel => 'Password';

  @override
  String get authRememberMe => 'Stay signed in';

  @override
  String get authSignInButton => 'Sign in';

  @override
  String get authSignOutButton => 'Sign out';

  @override
  String get authDisconnectedTitle => 'Not signed in';

  @override
  String get authTapToSignIn => 'Click to sign in';

  @override
  String get chatNoModels => 'No models available';

  @override
  String get chatAttachTooltip => 'Attach a file';

  @override
  String get chatConnectPromptHint =>
      'Sign in to your server to start chatting...';

  @override
  String get chatStopTooltip => 'Stop generating';

  @override
  String get chatSendTooltip => 'Send message';

  @override
  String get chatSelectModel => 'Select model';

  @override
  String get chatOptionsButton => 'Options';

  @override
  String get chatSearchOff => 'No web';

  @override
  String get chatSearchStandard => 'Web';

  @override
  String get chatSearchFull => 'Deep web';

  @override
  String get chatHistoryEco => 'Eco';

  @override
  String get chatHistoryAuto => 'Auto';

  @override
  String get chatHistoryFull => 'Full';

  @override
  String get chatHistoryNone => 'None';

  @override
  String get chatToolsLabel => 'Built-in tools';

  @override
  String get chatTemperatureLabel => 'Temperature';

  @override
  String get chatThinkingLive => 'Thinking';

  @override
  String get chatThinkingDone => 'Thought process';

  @override
  String get chatGenerating => 'Ratatosk is thinking...';

  @override
  String get chatCopy => 'Copy';

  @override
  String get chatCopied => 'Copied';

  @override
  String get chatHookApprove => 'Approve';

  @override
  String get chatHookDeny => 'Deny';

  @override
  String get chatHookApproved => 'Approved';

  @override
  String get chatHookDenied => 'Denied';

  @override
  String get chatLoading => 'Loading conversation...';

  @override
  String get chatFilterModelsHint => 'Filter models...';

  @override
  String get chatRefreshModelsTooltip => 'Refresh live models & pricing';

  @override
  String get settingsModels => 'Models & model.yaml';

  @override
  String get modelsPreferredSection => 'Preferred models (model.yaml)';

  @override
  String get modelsManageYamlTooltip => 'Configure model.yaml in Settings';

  @override
  String get modelsPreferredEmptyHint => 'No preferred models configured yet.';

  @override
  String get modelsConfigureButton => 'Configure';

  @override
  String get modelsProvidersSection => 'By provider';

  @override
  String get modelsStatusDeprecated =>
      'Deprecated model — slated for retirement';

  @override
  String get modelsStatusRemoved =>
      'Removed or unavailable (kept in model.yaml)';

  @override
  String get modelsPinFavoriteTooltip => 'Pin / unpin in model.yaml';

  @override
  String get modelsSettingsTitle => 'Preferred Models & model.yaml';

  @override
  String get modelsSettingsSubtitle =>
      'Choose your preferred models per task across all providers. Order is preserved and models are never auto-deleted.';

  @override
  String get modelsModeVisual => 'Visual';

  @override
  String get modelsModeYaml => 'Raw YAML';

  @override
  String get modelsSyncToDbLabel => 'Sync model.yaml to database';

  @override
  String get modelsSyncStateCloud => 'Synced (DB)';

  @override
  String get modelsSyncStateLocal => 'Local only';

  @override
  String get modelsSaveYaml => 'Save model.yaml';

  @override
  String get modelsTaskText => 'Text & Chat';

  @override
  String get modelsTaskImage => 'Images';

  @override
  String get modelsTaskEmbeddings => 'Embeddings (RAG)';

  @override
  String get modelsTaskTts => 'Speech (TTS)';

  @override
  String get modelsTaskStt => 'Transcription (STT)';

  @override
  String get modelsTaskVideo => 'Video';

  @override
  String get modelsTaskMusic => 'Music';

  @override
  String get modelsTaskLive => 'Live';

  @override
  String get modelsOrderHint => 'order matters (#1 = default)';

  @override
  String get modelsAddButton => 'Add';

  @override
  String get modelsTaskEmpty =>
      'No preferred models for this task yet.\nClick Add or star any model from the chat picker.';

  @override
  String get modelsDefaultBadge => 'Default';

  @override
  String get modelsManualIdHint =>
      'Or enter a model ID manually (e.g. openai/gpt-4o)...';
}
