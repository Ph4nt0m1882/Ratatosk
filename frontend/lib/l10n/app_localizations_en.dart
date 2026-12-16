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
  String get loginTagline => 'Unified AI orchestrator on Yggdrasil';

  @override
  String get loginServerLabel => 'Ratatosk Server';

  @override
  String get loginUsernameLabel => 'Username';

  @override
  String get loginPasswordLabel => 'Password';

  @override
  String get loginSubmitButton => 'Sign in';

  @override
  String get loginOfflinePreview => 'Explore interface offline';

  @override
  String themeButtonLabel(String themeName) {
    return 'Theme: $themeName';
  }

  @override
  String get languageLabel => 'Language';

  @override
  String get languageEnglish => 'English';

  @override
  String get languageFrench => 'Français';

  @override
  String get sidebarSubtitle => 'Chat notebook';

  @override
  String get sidebarCollapseTooltip => 'Collapse notebook';

  @override
  String get sidebarNewChat => 'New chat';

  @override
  String get sidebarMyChats => 'My chats';

  @override
  String get sidebarEmptyChats => 'No stories yet.\nAsk your first question!';

  @override
  String get sidebarRoleAdmin => 'Guardian (Admin)';

  @override
  String get sidebarRoleMember => 'Explorer';

  @override
  String get sidebarOpenSettings => 'Open settings';

  @override
  String get sidebarLogout => 'Sign out';

  @override
  String get topBarOpenChats => 'Chats';

  @override
  String get topBarOpenChatsTooltip => 'Open chat notebook';

  @override
  String topBarThemeTooltip(String themeName) {
    return 'Change colors ($themeName)';
  }

  @override
  String get topBarSettingsTooltip => 'Settings';

  @override
  String welcomeMorning(String name) {
    return 'Good morning, $name!';
  }

  @override
  String welcomeAfternoon(String name) {
    return 'Good afternoon, $name!';
  }

  @override
  String welcomeEvening(String name) {
    return 'Good evening, $name!';
  }

  @override
  String get welcomeSubtitle =>
      'What shall we discover, invent, or create today?';

  @override
  String hubComingSoon(String modeName, String details) {
    return '$modeName — Coming soon ($details)';
  }

  @override
  String get hubDrawTitle => 'Imagine a drawing';

  @override
  String get hubDrawSubtitle =>
      'Dedicated studio for image creation, retouching, and manipulation';

  @override
  String get hubDrawDetails => 'Image editor & studio';

  @override
  String get hubExploreTitle => 'Explore the world';

  @override
  String get hubExploreSubtitle =>
      'Interactive news map, research, and passion feed';

  @override
  String get hubExploreDetails => 'World news map, research & passions';

  @override
  String get hubLearnTitle => 'Learn & Write';

  @override
  String get hubLearnSubtitle =>
      'NotebookLM-style studio: courses, emails, stories, and recipes';

  @override
  String get hubLearnDetails => 'Source notebooks, learning & writing';

  @override
  String get hubPlayTitle => 'Play';

  @override
  String get hubPlaySubtitle =>
      'AI Tamagotchi, procedural dungeons, and Layton-style riddles';

  @override
  String get hubPlayDetails => 'AI Tamagotchi, Mystery Dungeon & Riddles';

  @override
  String get welcomeResumeSection => 'Pick up where you left off';

  @override
  String get composerHint =>
      'Write a message, @ to activate a rule, / for commands...';

  @override
  String get composerAttach => 'Attach';

  @override
  String get composerAttachTooltip => 'Attach an image or file';

  @override
  String get composerSend => 'Send';

  @override
  String get composerSending => 'Working...';

  @override
  String get composerChangeModelTooltip => 'Change model for this message';

  @override
  String get composerWebTooltip => 'Choose web search mode';

  @override
  String get webOffTitle => 'Offline';

  @override
  String get webOffDesc => 'Answers using internal knowledge only';

  @override
  String get webStandardTitle => 'Internet';

  @override
  String get webStandardDesc => 'Searches the web when needed';

  @override
  String get webDeepTitle => 'Deep Web';

  @override
  String get webDeepDesc => 'Explores and cross-checks multiple sources';

  @override
  String get composerMemoryTooltip => 'Choose conversation memory';

  @override
  String get memEcoTitle => 'Eco Memory';

  @override
  String get memEcoDesc => 'Keeps key context efficiently (recommended)';

  @override
  String get memAutoTitle => 'Auto Memory';

  @override
  String get memAutoDesc => 'Automatically adapts history to your prompt';

  @override
  String get memFullTitle => 'Full Memory';

  @override
  String get memFullDesc => 'Reads the entire conversation history';

  @override
  String get memFixedTitle => 'Short Memory';

  @override
  String get memFixedDesc => 'Only keeps the most recent messages';

  @override
  String get memNoneTitle => 'No Memory';

  @override
  String get memNoneDesc => 'Every message starts from a blank slate';

  @override
  String get msgInternalThinking => 'Internal reasoning';

  @override
  String get msgCopyCode => 'Copy';

  @override
  String get msgCopiedCode => 'Copied';

  @override
  String get msgDownloadTooltip => 'Download';

  @override
  String get modelSelectorTitle => 'Select a model';

  @override
  String get modelSelectorRefreshTooltip => 'Refresh from GitHub registry';

  @override
  String get modelSelectorSearchHint =>
      'Search a model (Argon, Carbon, Hydrogen, Gemma...)';

  @override
  String modelSelectorEmptySearch(String query) {
    return 'No model matches \"$query\".';
  }

  @override
  String modelSelectorFavorites(int count) {
    return 'Favorites ($count)';
  }

  @override
  String modelSelectorCount(int count) {
    return '$count models';
  }

  @override
  String get modelSelectorRecommendedSection => 'Recommended models';

  @override
  String modelSelectorAllModels(int count) {
    return 'All models ($count)';
  }

  @override
  String get modelSelectorRecommendedBadge => 'Recommended';

  @override
  String get modelSelectorFreeLocal => 'Free / Local';

  @override
  String get modelSelectorAddFav => 'Add to favorites';

  @override
  String get modelSelectorRemoveFav => 'Remove from favorites';

  @override
  String get settingsTitle => 'Settings';

  @override
  String get settingsClose => 'Close';

  @override
  String get settingsNavGeneralTitle => 'My Space';

  @override
  String get settingsNavGeneralSub => 'Profile, language & tools';

  @override
  String get settingsNavThemesTitle => 'Colors & Themes';

  @override
  String get settingsNavThemesSub => 'Change visual mood';

  @override
  String get settingsNavA11yTitle => 'Visual Comfort';

  @override
  String get settingsNavA11ySub => 'Colorblindness & contrast';

  @override
  String get settingsNavAdminTitle => 'Administration';

  @override
  String get settingsNavAdminSub => 'Server & System Prompts';

  @override
  String get themesSectionTitle => 'Appearance Settings';

  @override
  String get themesSectionSubtitle =>
      'Choose the application theme. \"HC\" themes provide high contrast.';

  @override
  String get themesSystemHeader => 'System Themes';

  @override
  String get themesCustomHeader => 'Custom Themes';

  @override
  String get themesCreateButton => 'Create a theme';

  @override
  String get a11ySectionTitle => 'Accessibility & Colorblindness';

  @override
  String get a11ySectionSubtitle =>
      'High-legibility palettes calibrated for protanopia, deuteranopia, tritanopia, and achromatopsia.';

  @override
  String get a11yModesHeader => 'Accessibility Themes (4 modes)';

  @override
  String get generalSectionTitle => 'General Settings';

  @override
  String get generalSectionSubtitle =>
      'Manage your language, profile, and personal MCP tool servers.';

  @override
  String get generalAccountHeader => 'My Account';

  @override
  String get generalConnectedUser => 'Signed in as';

  @override
  String get generalRoleLabel => 'Role';

  @override
  String get generalRoleAdmin => 'Administrator';

  @override
  String get generalRoleStandard => 'Standard user';

  @override
  String get generalBackendServer => 'Backend server';

  @override
  String get generalActiveTheme => 'Active theme';

  @override
  String get generalUsernameField => 'Username';

  @override
  String get generalEmailField => 'Email (optional)';

  @override
  String get generalPasswordField => 'New password (leave blank to keep)';

  @override
  String get generalUpdateButton => 'Update';

  @override
  String get generalProfileUpdated => 'Profile updated successfully.';

  @override
  String generalMcpHeader(int count) {
    return 'MCP Servers ($count)';
  }

  @override
  String get generalMcpImportJson => 'Import JSON';

  @override
  String get generalMcpAdd => 'Add';

  @override
  String get generalMcpEmpty =>
      'No MCP server configured. Add a server or import a JSON config to extend available tools.';

  @override
  String get adminRestricted => 'Restricted to administrators.';

  @override
  String get adminSectionTitle => 'Administration';

  @override
  String get adminSectionSubtitle =>
      'System Prompts management (admin only), server settings, users, and global MCP.';

  @override
  String adminTabPrompts(int count) {
    return 'System Prompts ($count)';
  }

  @override
  String get adminTabServer => 'Server Settings';

  @override
  String adminTabUsers(int count) {
    return 'Users ($count)';
  }

  @override
  String adminTabGlobalMcp(int count) {
    return 'Global MCP ($count)';
  }

  @override
  String get commonCancel => 'Cancel';

  @override
  String get commonSave => 'Save';

  @override
  String get commonDelete => 'Delete';

  @override
  String get commonRefresh => 'Refresh';

  @override
  String get signalsLabel => 'Signals';

  @override
  String get signalsSubtitle =>
      'Choose which live details accompany your message.';

  @override
  String get signalsExpandTooltip => 'Expand signals';

  @override
  String get signalsCollapseTooltip => 'Collapse signals';

  @override
  String get signalsDateTimeTitle => 'Date & Time';

  @override
  String get signalsDateTimeDesc => 'Local clock & timezone';

  @override
  String get signalsLocaleTitle => 'App Language';

  @override
  String get signalsLocaleDesc => 'Active UI language';

  @override
  String get signalsDeviceTitle => 'Device';

  @override
  String get signalsLocationTitle => 'Location';

  @override
  String get signalsLocationDesc => 'City or coordinates';

  @override
  String get signalsWeatherTitle => 'Local Weather';

  @override
  String get signalsWeatherDesc => 'Live sky & temperature';

  @override
  String get signalsClipboardTitle => 'Clipboard';

  @override
  String get signalsClipboardDesc => 'Attach copied text';

  @override
  String get signalsCityHint => 'Search street, address, or city...';

  @override
  String get signalsDetectButton => 'Locate me';

  @override
  String get signalsCoarseLocationHint =>
      'Approximate network position — click the map or search your street for exact precision';

  @override
  String get signalsStagingEmpty =>
      'Click to attach an image or file to your message';

  @override
  String get signalsMapClickHint =>
      'Click anywhere on the map to place your exact pin';

  @override
  String get signalsWeatherNeedLocation =>
      'Select a location on the map first to load live local weather.';

  @override
  String get signalsOpenMapButton => 'Choose on map';

  @override
  String get signalsClipboardEmpty => 'Your clipboard is currently empty.';

  @override
  String get signalsClipboardRefresh => 'Read clipboard';

  @override
  String get signalsSharedBadge => 'Shared with message';

  @override
  String get signalsNotSharedBadge => 'Not shared';

  @override
  String get signalsAttachmentsLabel => 'Attachments';

  @override
  String get settingsNavCustomizationsTitle => 'AI Context';

  @override
  String get settingsNavCustomizationsSub => 'Persona, rules & /commands';

  @override
  String get custSectionTitle => 'Dynamic AI Context';

  @override
  String get custSectionSubtitle =>
      'Shape your Persona memory, behavioral Rules (@), and Slash Commands (/).';

  @override
  String custTabPersona(int count) {
    return 'Persona ($count)';
  }

  @override
  String custTabRules(int count) {
    return 'Rules ($count)';
  }

  @override
  String custTabCommands(int count) {
    return 'Commands ($count)';
  }

  @override
  String get custOfflineNotice =>
      'Connect to a live Ratatosk server to manage Persona, Rules, and Commands.';

  @override
  String get custScopeGlobal => 'Global';

  @override
  String get custScopePersonal => 'Personal';

  @override
  String get custGlobalToggle => 'Global (shared with all users — Admin)';

  @override
  String get custImportMarkdown => 'Import .md';

  @override
  String get custAddButton => 'Create';

  @override
  String get custEditTooltip => 'Edit';

  @override
  String get personaIntro =>
      'Core facets are always included in your profile. Thematic facets are recalled automatically by semantic vector search and enriched in the background.';

  @override
  String get personaAddButton => 'Add facet';

  @override
  String get personaEmpty =>
      'No Persona facets yet. Add your core preferences or chat naturally so Ratatosk learns over time.';

  @override
  String get personaCoreBadge => 'Core (Always)';

  @override
  String get personaSemanticBadge => 'Semantic Vector';

  @override
  String get personaTitleField =>
      'Facet title (e.g. Tech Stack, Culinary Tastes)';

  @override
  String get personaItemsField =>
      'Bullet points (one fact or preference per line)';

  @override
  String get personaCoreToggle =>
      'Core facet (always injected in every conversation)';

  @override
  String get rulesIntro =>
      'Combine permanent guardrails, semantic auto-rules, @manual mentions, and file/task scoped rules.';

  @override
  String get rulesEmpty =>
      'No rules configured yet. Create a rule or import a Markdown (.md / .mdc) file.';

  @override
  String get ruleModeAlways => 'Always';

  @override
  String get ruleModeAuto => 'Auto (Vector)';

  @override
  String get ruleModeManual => 'Manual (@mention)';

  @override
  String get ruleModeScoped => 'Scoped (Files / Tasks)';

  @override
  String get ruleNameField => 'Rule slug (e.g. concise-code, safe-images)';

  @override
  String get ruleDescField => 'Short description (optional)';

  @override
  String get ruleTriggerField => 'Trigger mode';

  @override
  String get ruleAppRulesField =>
      'When should this auto-trigger? (semantic description)';

  @override
  String get ruleFilePatternsField =>
      'File patterns / MIME globs (comma-separated, e.g. *.dart, image/*)';

  @override
  String get ruleTargetTasksLabel =>
      'Target AI capabilities (optional filter or scoped trigger)';

  @override
  String get ruleContentField => 'Rule instructions (Markdown)';

  @override
  String commandsIntro(String placeholder) {
    return 'Type /command at the start of a message. Use $placeholder in the template to inject trailing text.';
  }

  @override
  String get commandsEmpty =>
      'No slash commands yet. Create a /command or import a .md file.';

  @override
  String get commandNameField =>
      'Command name without / (e.g. translate, review-pr)';

  @override
  String get commandDescField => 'Short description (shown in / autocomplete)';

  @override
  String commandContentField(String placeholder) {
    return 'Prompt template (supports $placeholder placeholder)';
  }

  @override
  String get composerCommandsHeader => 'Slash Commands';

  @override
  String get composerRulesHeader => 'Rules (@mention)';

  @override
  String get composerManageCustomizations => 'Manage';

  @override
  String get composerCustomizationsPill => 'Rules & /';

  @override
  String get composerCustomizationsTooltip =>
      'Manage Persona, @rules, and /commands';

  @override
  String adminTabAiProviders(int count) {
    return 'AI Servers ($count)';
  }

  @override
  String get adminProvidersHeader => 'OpenAI-Compatible AI Servers';

  @override
  String get adminProvidersSubtitle =>
      'Connect self-hosted servers (vLLM, Ollama, llama.cpp) or compatible APIs.';

  @override
  String get adminProvidersAddButton => 'Add server';

  @override
  String get adminProvidersTestButton => 'Test';

  @override
  String get adminProvidersEmpty =>
      'No OpenAI-compatible server configured yet. Add a local vLLM, Ollama, or llama.cpp endpoint to expose its models in Ratatosk.';

  @override
  String get adminProviderIdField => 'Provider ID (slug)';

  @override
  String get adminProviderNameField => 'Display name';

  @override
  String get adminProviderUrlField =>
      'Base URL (e.g. http://localhost:8001/v1)';

  @override
  String get adminProviderApiKeyField => 'API Key (optional)';

  @override
  String get adminProviderClearKeyLabel => 'Clear stored API key';

  @override
  String get adminProviderEngineField => 'Engine type';

  @override
  String get adminProviderContextField => 'Default context window';

  @override
  String get adminProviderToolsToggle =>
      'Enable tool calling (builtin & MCP tools)';

  @override
  String get adminProviderVisionToggle => 'Enable image attachments (vision)';

  @override
  String get dockerDeployButton => 'Deploy via Docker';

  @override
  String get dockerDeployTitle => 'Deploy Local / Remote AI Server (Docker)';

  @override
  String get dockerPresetsLabel => 'Quick presets (optimized for 8 GB VRAM)';

  @override
  String get dockerModelField => 'Model ID (HuggingFace or Ollama tag)';

  @override
  String get dockerPortField => 'Host port';

  @override
  String get dockerUseGpuToggle => 'Use NVIDIA GPU (--gpus all)';

  @override
  String get dockerGpuReadySub => 'CUDA GPU passthrough is ready in Docker';

  @override
  String get dockerGpuNotReadySub =>
      'GPU passthrough not configured — disable for CPU mode (Ollama / llama.cpp)';

  @override
  String get dockerAdvancedOptions =>
      'Advanced options (quantization, token, remote DOCKER_HOST)';

  @override
  String get dockerLaunchButton => 'Deploy & Connect';

  @override
  String get dockerRunInBackground => 'Run in background';

  @override
  String dockerManagedContainersHeader(int count) {
    return 'Managed Docker Containers ($count)';
  }
}
