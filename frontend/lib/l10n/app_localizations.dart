import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';
import 'package:material_ui/material_ui.dart' show GlobalMaterialLocalizations;
import 'package:intl/intl.dart' as intl;

import 'app_localizations_en.dart';
import 'app_localizations_fr.dart';

// ignore_for_file: type=lint

/// Callers can lookup localized strings with an instance of AppLocalizations
/// returned by `AppLocalizations.of(context)`.
///
/// Applications need to include `AppLocalizations.delegate()` in their app's
/// `localizationDelegates` list, and the locales they support in the app's
/// `supportedLocales` list. For example:
///
/// ```dart
/// import 'l10n/app_localizations.dart';
///
/// return MaterialApp(
///   localizationsDelegates: AppLocalizations.localizationsDelegates,
///   supportedLocales: AppLocalizations.supportedLocales,
///   home: MyApplicationHome(),
/// );
/// ```
///
/// ## Update pubspec.yaml
///
/// Please make sure to update your pubspec.yaml to include the following
/// packages:
///
/// ```yaml
/// dependencies:
///   # Internationalization support.
///   flutter_localizations:
///     sdk: flutter
///   intl: any # Use the pinned version from flutter_localizations
///
///   # Rest of dependencies
/// ```
///
/// ## iOS Applications
///
/// iOS applications define key application metadata, including supported
/// locales, in an Info.plist file that is built into the application bundle.
/// To configure the locales supported by your app, you’ll need to edit this
/// file.
///
/// First, open your project’s ios/Runner.xcworkspace Xcode workspace file.
/// Then, in the Project Navigator, open the Info.plist file under the Runner
/// project’s Runner folder.
///
/// Next, select the Information Property List item, select Add Item from the
/// Editor menu, then select Localizations from the pop-up menu.
///
/// Select and expand the newly-created Localizations item then, for each
/// locale your application supports, add a new item and select the locale
/// you wish to add from the pop-up menu in the Value field. This list should
/// be consistent with the languages listed in the AppLocalizations.supportedLocales
/// property.
abstract class AppLocalizations {
  AppLocalizations(String locale)
    : localeName = intl.Intl.canonicalizedLocale(locale.toString());

  final String localeName;

  static AppLocalizations? of(BuildContext context) {
    return Localizations.of<AppLocalizations>(context, AppLocalizations);
  }

  static const LocalizationsDelegate<AppLocalizations> delegate =
      _AppLocalizationsDelegate();

  /// A list of this localizations delegate along with the default localizations
  /// delegates.
  ///
  /// Returns a list of localizations delegates containing this delegate along with
  /// GlobalMaterialLocalizations.delegates.
  ///
  /// Additional delegates can be added by appending to this list in
  /// MaterialApp. This list does not have to be used at all if a custom list
  /// of delegates is preferred or required.
  static const List<LocalizationsDelegate<dynamic>> localizationsDelegates =
      <LocalizationsDelegate<dynamic>>[
        delegate,
        ...GlobalMaterialLocalizations.delegates,
      ];

  /// A list of this localizations delegate's supported locales.
  static const List<Locale> supportedLocales = <Locale>[
    Locale('en'),
    Locale('fr'),
  ];

  /// No description provided for @appTitle.
  ///
  /// In en, this message translates to:
  /// **'Ratatosk'**
  String get appTitle;

  /// No description provided for @appTagline.
  ///
  /// In en, this message translates to:
  /// **'Universal, open-source & self-hosted AI orchestrator'**
  String get appTagline;

  /// No description provided for @sidebarSubtitle.
  ///
  /// In en, this message translates to:
  /// **'Conversation notebook'**
  String get sidebarSubtitle;

  /// No description provided for @sidebarCollapseTooltip.
  ///
  /// In en, this message translates to:
  /// **'Collapse sidebar'**
  String get sidebarCollapseTooltip;

  /// No description provided for @sidebarExpandTooltip.
  ///
  /// In en, this message translates to:
  /// **'Show notebook'**
  String get sidebarExpandTooltip;

  /// No description provided for @sidebarNewChat.
  ///
  /// In en, this message translates to:
  /// **'New conversation'**
  String get sidebarNewChat;

  /// No description provided for @sidebarMyChats.
  ///
  /// In en, this message translates to:
  /// **'My conversations'**
  String get sidebarMyChats;

  /// No description provided for @sidebarEmptyChats.
  ///
  /// In en, this message translates to:
  /// **'No conversations yet.\nAsk anything or pick a space!'**
  String get sidebarEmptyChats;

  /// No description provided for @sidebarRoleAdmin.
  ///
  /// In en, this message translates to:
  /// **'Guardian (Admin)'**
  String get sidebarRoleAdmin;

  /// No description provided for @sidebarRoleMember.
  ///
  /// In en, this message translates to:
  /// **'Explorer'**
  String get sidebarRoleMember;

  /// No description provided for @sidebarOpenSettings.
  ///
  /// In en, this message translates to:
  /// **'Settings'**
  String get sidebarOpenSettings;

  /// No description provided for @welcomeMorning.
  ///
  /// In en, this message translates to:
  /// **'Good morning!'**
  String get welcomeMorning;

  /// No description provided for @welcomeAfternoon.
  ///
  /// In en, this message translates to:
  /// **'Good afternoon!'**
  String get welcomeAfternoon;

  /// No description provided for @welcomeEvening.
  ///
  /// In en, this message translates to:
  /// **'Good evening!'**
  String get welcomeEvening;

  /// No description provided for @welcomeSubtitle.
  ///
  /// In en, this message translates to:
  /// **'What would you like to explore, learn, build, or play today?'**
  String get welcomeSubtitle;

  /// No description provided for @composerPlaceholder.
  ///
  /// In en, this message translates to:
  /// **'Write a message, /command, or @rule...'**
  String get composerPlaceholder;

  /// No description provided for @hubDrawTitle.
  ///
  /// In en, this message translates to:
  /// **'Imagine & Draw'**
  String get hubDrawTitle;

  /// No description provided for @hubDrawSubtitle.
  ///
  /// In en, this message translates to:
  /// **'Dedicated visual studio to generate, retouch, and compose images & media'**
  String get hubDrawSubtitle;

  /// No description provided for @hubExploreTitle.
  ///
  /// In en, this message translates to:
  /// **'Explore the World'**
  String get hubExploreTitle;

  /// No description provided for @hubExploreSubtitle.
  ///
  /// In en, this message translates to:
  /// **'Interactive live world map, deep web research, and passion tracking'**
  String get hubExploreSubtitle;

  /// No description provided for @hubLearnTitle.
  ///
  /// In en, this message translates to:
  /// **'Learn & Write'**
  String get hubLearnTitle;

  /// No description provided for @hubLearnSubtitle.
  ///
  /// In en, this message translates to:
  /// **'NotebookLM-style studio powered by your RAG documents, courses, and notes'**
  String get hubLearnSubtitle;

  /// No description provided for @hubPlayTitle.
  ///
  /// In en, this message translates to:
  /// **'Play with AI'**
  String get hubPlayTitle;

  /// No description provided for @hubPlaySubtitle.
  ///
  /// In en, this message translates to:
  /// **'AI Tamagotchi, procedural mystery dungeons, puzzles, and community mods'**
  String get hubPlaySubtitle;

  /// No description provided for @backToHome.
  ///
  /// In en, this message translates to:
  /// **'Back to home'**
  String get backToHome;

  /// No description provided for @settingsTitle.
  ///
  /// In en, this message translates to:
  /// **'Settings & Studio'**
  String get settingsTitle;

  /// No description provided for @settingsAccountCards.
  ///
  /// In en, this message translates to:
  /// **'Account, API Cards & Costs'**
  String get settingsAccountCards;

  /// No description provided for @settingsCustomizations.
  ///
  /// In en, this message translates to:
  /// **'AI Studio (Persona, Rules, Skills, Hooks)'**
  String get settingsCustomizations;

  /// No description provided for @settingsModules.
  ///
  /// In en, this message translates to:
  /// **'Modules & Connectors'**
  String get settingsModules;

  /// No description provided for @settingsAppearance.
  ///
  /// In en, this message translates to:
  /// **'Appearance & Accessibility'**
  String get settingsAppearance;

  /// No description provided for @settingsAdmin.
  ///
  /// In en, this message translates to:
  /// **'Server, Governance & Docker'**
  String get settingsAdmin;

  /// No description provided for @settingsAbout.
  ///
  /// In en, this message translates to:
  /// **'About & Open Source Credits'**
  String get settingsAbout;

  /// No description provided for @navChat.
  ///
  /// In en, this message translates to:
  /// **'Home & Chat'**
  String get navChat;

  /// No description provided for @navAppearance.
  ///
  /// In en, this message translates to:
  /// **'Appearance'**
  String get navAppearance;

  /// No description provided for @navAbout.
  ///
  /// In en, this message translates to:
  /// **'About & Credits'**
  String get navAbout;

  /// No description provided for @cmdPaletteHint.
  ///
  /// In en, this message translates to:
  /// **'Type a command or search... (Ctrl+K)'**
  String get cmdPaletteHint;

  /// No description provided for @cmdPaletteEmpty.
  ///
  /// In en, this message translates to:
  /// **'No matching command.'**
  String get cmdPaletteEmpty;

  /// No description provided for @cmdToggleLanguage.
  ///
  /// In en, this message translates to:
  /// **'Switch language (FR / EN)'**
  String get cmdToggleLanguage;

  /// No description provided for @cmdOpenSettings.
  ///
  /// In en, this message translates to:
  /// **'Open Settings'**
  String get cmdOpenSettings;

  /// No description provided for @cmdOpenAppearance.
  ///
  /// In en, this message translates to:
  /// **'Open theme studio'**
  String get cmdOpenAppearance;

  /// No description provided for @cmdOpenAbout.
  ///
  /// In en, this message translates to:
  /// **'Open About & Credits'**
  String get cmdOpenAbout;

  /// No description provided for @cmdSplitPane.
  ///
  /// In en, this message translates to:
  /// **'Open side-by-side:'**
  String get cmdSplitPane;

  /// No description provided for @catNavigation.
  ///
  /// In en, this message translates to:
  /// **'Spaces'**
  String get catNavigation;

  /// No description provided for @catAppearance.
  ///
  /// In en, this message translates to:
  /// **'Appearance'**
  String get catAppearance;

  /// No description provided for @catWorkspace.
  ///
  /// In en, this message translates to:
  /// **'Workspace'**
  String get catWorkspace;

  /// No description provided for @catSystem.
  ///
  /// In en, this message translates to:
  /// **'System'**
  String get catSystem;

  /// No description provided for @workspaceDetachTooltip.
  ///
  /// In en, this message translates to:
  /// **'Detach into a new window'**
  String get workspaceDetachTooltip;

  /// No description provided for @workspaceCloseTooltip.
  ///
  /// In en, this message translates to:
  /// **'Close pane'**
  String get workspaceCloseTooltip;

  /// No description provided for @workspaceReattach.
  ///
  /// In en, this message translates to:
  /// **'Reattach'**
  String get workspaceReattach;

  /// No description provided for @themeStudioTitle.
  ///
  /// In en, this message translates to:
  /// **'Appearance & Themes'**
  String get themeStudioTitle;

  /// No description provided for @themeStudioSubtitle.
  ///
  /// In en, this message translates to:
  /// **'6 built-in themes, 4 color-vision palettes, and your custom creations.'**
  String get themeStudioSubtitle;

  /// No description provided for @themeSectionSystem.
  ///
  /// In en, this message translates to:
  /// **'System & Lore Themes (6)'**
  String get themeSectionSystem;

  /// No description provided for @themeSectionAccessibility.
  ///
  /// In en, this message translates to:
  /// **'Color-Vision Accessibility (4)'**
  String get themeSectionAccessibility;

  /// No description provided for @themeSectionCustom.
  ///
  /// In en, this message translates to:
  /// **'Custom Themes'**
  String get themeSectionCustom;

  /// No description provided for @themeCreateCustom.
  ///
  /// In en, this message translates to:
  /// **'Create custom theme'**
  String get themeCreateCustom;

  /// No description provided for @themeNameLabel.
  ///
  /// In en, this message translates to:
  /// **'Theme name'**
  String get themeNameLabel;

  /// No description provided for @themeNameHint.
  ///
  /// In en, this message translates to:
  /// **'e.g. Nordic Dusk'**
  String get themeNameHint;

  /// No description provided for @themeDarkMode.
  ///
  /// In en, this message translates to:
  /// **'Dark palette'**
  String get themeDarkMode;

  /// No description provided for @themeAccentLabel.
  ///
  /// In en, this message translates to:
  /// **'Accent color'**
  String get themeAccentLabel;

  /// No description provided for @themeBackgroundLabel.
  ///
  /// In en, this message translates to:
  /// **'Background'**
  String get themeBackgroundLabel;

  /// No description provided for @themeSave.
  ///
  /// In en, this message translates to:
  /// **'Save theme'**
  String get themeSave;

  /// No description provided for @themeSaved.
  ///
  /// In en, this message translates to:
  /// **'Saved'**
  String get themeSaved;

  /// No description provided for @themeDelete.
  ///
  /// In en, this message translates to:
  /// **'Delete'**
  String get themeDelete;

  /// No description provided for @themeConfirmDelete.
  ///
  /// In en, this message translates to:
  /// **'Confirm?'**
  String get themeConfirmDelete;

  /// No description provided for @themeCancel.
  ///
  /// In en, this message translates to:
  /// **'Cancel'**
  String get themeCancel;

  /// No description provided for @aboutSpecsHeading.
  ///
  /// In en, this message translates to:
  /// **'Technical specifications'**
  String get aboutSpecsHeading;

  /// No description provided for @aboutCreditsHeading.
  ///
  /// In en, this message translates to:
  /// **'Open Source credits & acknowledgements'**
  String get aboutCreditsHeading;

  /// No description provided for @aboutSecretsLabel.
  ///
  /// In en, this message translates to:
  /// **'Hidden details found'**
  String get aboutSecretsLabel;

  /// No description provided for @tutoHowItWorks.
  ///
  /// In en, this message translates to:
  /// **'How does this space work?'**
  String get tutoHowItWorks;

  /// No description provided for @tutoSpaceSummary.
  ///
  /// In en, this message translates to:
  /// **'Each card on the home screen is a full integrated workspace — not just a prompt template. You can even open it side-by-side with your chat.'**
  String get tutoSpaceSummary;

  /// No description provided for @tutoWorkspaceStep1.
  ///
  /// In en, this message translates to:
  /// **'Click a concept card to enter its dedicated interactive studio.'**
  String get tutoWorkspaceStep1;

  /// No description provided for @tutoWorkspaceStep2.
  ///
  /// In en, this message translates to:
  /// **'Use the split icon on a card to keep your chat open next to it.'**
  String get tutoWorkspaceStep2;

  /// No description provided for @tutoWorkspaceStep3.
  ///
  /// In en, this message translates to:
  /// **'Open Settings (bottom-left) anytime for themes, API cards, skills, or server setup.'**
  String get tutoWorkspaceStep3;

  /// No description provided for @placeholderLotReady.
  ///
  /// In en, this message translates to:
  /// **'Integrated workspace scaffold ready — connecting to backend endpoints in its dedicated milestone.'**
  String get placeholderLotReady;

  /// No description provided for @actionOpenSplit.
  ///
  /// In en, this message translates to:
  /// **'Split view'**
  String get actionOpenSplit;

  /// No description provided for @eggSquirrelTitle.
  ///
  /// In en, this message translates to:
  /// **'Yggdrasil\'s Messenger'**
  String get eggSquirrelTitle;

  /// No description provided for @eggSquirrelMessage.
  ///
  /// In en, this message translates to:
  /// **'Ratatosk sprints across the World Tree — zero dropped frames!'**
  String get eggSquirrelMessage;

  /// No description provided for @eggVersionTitle.
  ///
  /// In en, this message translates to:
  /// **'Open Source Craft'**
  String get eggVersionTitle;

  /// No description provided for @eggVersionMessage.
  ///
  /// In en, this message translates to:
  /// **'Built with zero generic Material bloat and full respect for your RAM.'**
  String get eggVersionMessage;

  /// No description provided for @eggLoreTitle.
  ///
  /// In en, this message translates to:
  /// **'Between Eagle and Dragon'**
  String get eggLoreTitle;

  /// No description provided for @eggLoreMessage.
  ///
  /// In en, this message translates to:
  /// **'Secret command unlocked: Yggdrasil watches over Nidhogg.'**
  String get eggLoreMessage;

  /// No description provided for @authPanelTitle.
  ///
  /// In en, this message translates to:
  /// **'Connect to Ratatosk server'**
  String get authPanelTitle;

  /// No description provided for @authServerOnline.
  ///
  /// In en, this message translates to:
  /// **'Server online'**
  String get authServerOnline;

  /// No description provided for @authServerOffline.
  ///
  /// In en, this message translates to:
  /// **'Server offline'**
  String get authServerOffline;

  /// No description provided for @authServerUrlLabel.
  ///
  /// In en, this message translates to:
  /// **'Server URL'**
  String get authServerUrlLabel;

  /// No description provided for @authTestConnection.
  ///
  /// In en, this message translates to:
  /// **'Check'**
  String get authTestConnection;

  /// No description provided for @authUsernameLabel.
  ///
  /// In en, this message translates to:
  /// **'Username'**
  String get authUsernameLabel;

  /// No description provided for @authPasswordLabel.
  ///
  /// In en, this message translates to:
  /// **'Password'**
  String get authPasswordLabel;

  /// No description provided for @authRememberMe.
  ///
  /// In en, this message translates to:
  /// **'Stay signed in'**
  String get authRememberMe;

  /// No description provided for @authSignInButton.
  ///
  /// In en, this message translates to:
  /// **'Sign in'**
  String get authSignInButton;

  /// No description provided for @authSignOutButton.
  ///
  /// In en, this message translates to:
  /// **'Sign out'**
  String get authSignOutButton;

  /// No description provided for @authDisconnectedTitle.
  ///
  /// In en, this message translates to:
  /// **'Not signed in'**
  String get authDisconnectedTitle;

  /// No description provided for @authTapToSignIn.
  ///
  /// In en, this message translates to:
  /// **'Click to sign in'**
  String get authTapToSignIn;

  /// No description provided for @chatNoModels.
  ///
  /// In en, this message translates to:
  /// **'No models available'**
  String get chatNoModels;

  /// No description provided for @chatAttachTooltip.
  ///
  /// In en, this message translates to:
  /// **'Attach a file'**
  String get chatAttachTooltip;

  /// No description provided for @chatConnectPromptHint.
  ///
  /// In en, this message translates to:
  /// **'Sign in to your server to start chatting...'**
  String get chatConnectPromptHint;

  /// No description provided for @chatStopTooltip.
  ///
  /// In en, this message translates to:
  /// **'Stop generating'**
  String get chatStopTooltip;

  /// No description provided for @chatSendTooltip.
  ///
  /// In en, this message translates to:
  /// **'Send message'**
  String get chatSendTooltip;

  /// No description provided for @chatSelectModel.
  ///
  /// In en, this message translates to:
  /// **'Select model'**
  String get chatSelectModel;

  /// No description provided for @chatOptionsButton.
  ///
  /// In en, this message translates to:
  /// **'Options'**
  String get chatOptionsButton;

  /// No description provided for @chatSearchOff.
  ///
  /// In en, this message translates to:
  /// **'No web'**
  String get chatSearchOff;

  /// No description provided for @chatSearchStandard.
  ///
  /// In en, this message translates to:
  /// **'Web'**
  String get chatSearchStandard;

  /// No description provided for @chatSearchFull.
  ///
  /// In en, this message translates to:
  /// **'Deep web'**
  String get chatSearchFull;

  /// No description provided for @chatHistoryEco.
  ///
  /// In en, this message translates to:
  /// **'Eco'**
  String get chatHistoryEco;

  /// No description provided for @chatHistoryAuto.
  ///
  /// In en, this message translates to:
  /// **'Auto'**
  String get chatHistoryAuto;

  /// No description provided for @chatHistoryFull.
  ///
  /// In en, this message translates to:
  /// **'Full'**
  String get chatHistoryFull;

  /// No description provided for @chatHistoryNone.
  ///
  /// In en, this message translates to:
  /// **'None'**
  String get chatHistoryNone;

  /// No description provided for @chatToolsLabel.
  ///
  /// In en, this message translates to:
  /// **'Built-in tools'**
  String get chatToolsLabel;

  /// No description provided for @chatTemperatureLabel.
  ///
  /// In en, this message translates to:
  /// **'Temperature'**
  String get chatTemperatureLabel;

  /// No description provided for @chatThinkingLive.
  ///
  /// In en, this message translates to:
  /// **'Thinking'**
  String get chatThinkingLive;

  /// No description provided for @chatThinkingDone.
  ///
  /// In en, this message translates to:
  /// **'Thought process'**
  String get chatThinkingDone;

  /// No description provided for @chatGenerating.
  ///
  /// In en, this message translates to:
  /// **'Ratatosk is thinking...'**
  String get chatGenerating;

  /// No description provided for @chatCopy.
  ///
  /// In en, this message translates to:
  /// **'Copy'**
  String get chatCopy;

  /// No description provided for @chatCopied.
  ///
  /// In en, this message translates to:
  /// **'Copied'**
  String get chatCopied;

  /// No description provided for @chatHookApprove.
  ///
  /// In en, this message translates to:
  /// **'Approve'**
  String get chatHookApprove;

  /// No description provided for @chatHookDeny.
  ///
  /// In en, this message translates to:
  /// **'Deny'**
  String get chatHookDeny;

  /// No description provided for @chatHookApproved.
  ///
  /// In en, this message translates to:
  /// **'Approved'**
  String get chatHookApproved;

  /// No description provided for @chatHookDenied.
  ///
  /// In en, this message translates to:
  /// **'Denied'**
  String get chatHookDenied;

  /// No description provided for @chatLoading.
  ///
  /// In en, this message translates to:
  /// **'Loading conversation...'**
  String get chatLoading;

  /// No description provided for @chatFilterModelsHint.
  ///
  /// In en, this message translates to:
  /// **'Filter models...'**
  String get chatFilterModelsHint;

  /// No description provided for @chatRefreshModelsTooltip.
  ///
  /// In en, this message translates to:
  /// **'Refresh live models & pricing'**
  String get chatRefreshModelsTooltip;

  /// No description provided for @settingsModels.
  ///
  /// In en, this message translates to:
  /// **'Models & model.yaml'**
  String get settingsModels;

  /// No description provided for @modelsPreferredSection.
  ///
  /// In en, this message translates to:
  /// **'Preferred models (model.yaml)'**
  String get modelsPreferredSection;

  /// No description provided for @modelsManageYamlTooltip.
  ///
  /// In en, this message translates to:
  /// **'Configure model.yaml in Settings'**
  String get modelsManageYamlTooltip;

  /// No description provided for @modelsPreferredEmptyHint.
  ///
  /// In en, this message translates to:
  /// **'No preferred models configured yet.'**
  String get modelsPreferredEmptyHint;

  /// No description provided for @modelsConfigureButton.
  ///
  /// In en, this message translates to:
  /// **'Configure'**
  String get modelsConfigureButton;

  /// No description provided for @modelsProvidersSection.
  ///
  /// In en, this message translates to:
  /// **'By provider'**
  String get modelsProvidersSection;

  /// No description provided for @modelsStatusDeprecated.
  ///
  /// In en, this message translates to:
  /// **'Deprecated model — slated for retirement'**
  String get modelsStatusDeprecated;

  /// No description provided for @modelsStatusRemoved.
  ///
  /// In en, this message translates to:
  /// **'Removed or unavailable (kept in model.yaml)'**
  String get modelsStatusRemoved;

  /// No description provided for @modelsPinFavoriteTooltip.
  ///
  /// In en, this message translates to:
  /// **'Pin / unpin in model.yaml'**
  String get modelsPinFavoriteTooltip;

  /// No description provided for @modelsSettingsTitle.
  ///
  /// In en, this message translates to:
  /// **'Preferred Models & model.yaml'**
  String get modelsSettingsTitle;

  /// No description provided for @modelsSettingsSubtitle.
  ///
  /// In en, this message translates to:
  /// **'Choose your preferred models per task across all providers. Order is preserved and models are never auto-deleted.'**
  String get modelsSettingsSubtitle;

  /// No description provided for @modelsModeVisual.
  ///
  /// In en, this message translates to:
  /// **'Visual'**
  String get modelsModeVisual;

  /// No description provided for @modelsModeYaml.
  ///
  /// In en, this message translates to:
  /// **'Raw YAML'**
  String get modelsModeYaml;

  /// No description provided for @modelsSyncToDbLabel.
  ///
  /// In en, this message translates to:
  /// **'Sync model.yaml to database'**
  String get modelsSyncToDbLabel;

  /// No description provided for @modelsSyncStateCloud.
  ///
  /// In en, this message translates to:
  /// **'Synced (DB)'**
  String get modelsSyncStateCloud;

  /// No description provided for @modelsSyncStateLocal.
  ///
  /// In en, this message translates to:
  /// **'Local only'**
  String get modelsSyncStateLocal;

  /// No description provided for @modelsSaveYaml.
  ///
  /// In en, this message translates to:
  /// **'Save model.yaml'**
  String get modelsSaveYaml;

  /// No description provided for @modelsTaskText.
  ///
  /// In en, this message translates to:
  /// **'Text & Chat'**
  String get modelsTaskText;

  /// No description provided for @modelsTaskImage.
  ///
  /// In en, this message translates to:
  /// **'Images'**
  String get modelsTaskImage;

  /// No description provided for @modelsTaskEmbeddings.
  ///
  /// In en, this message translates to:
  /// **'Embeddings (RAG)'**
  String get modelsTaskEmbeddings;

  /// No description provided for @modelsTaskTts.
  ///
  /// In en, this message translates to:
  /// **'Speech (TTS)'**
  String get modelsTaskTts;

  /// No description provided for @modelsTaskStt.
  ///
  /// In en, this message translates to:
  /// **'Transcription (STT)'**
  String get modelsTaskStt;

  /// No description provided for @modelsTaskVideo.
  ///
  /// In en, this message translates to:
  /// **'Video'**
  String get modelsTaskVideo;

  /// No description provided for @modelsTaskMusic.
  ///
  /// In en, this message translates to:
  /// **'Music'**
  String get modelsTaskMusic;

  /// No description provided for @modelsTaskLive.
  ///
  /// In en, this message translates to:
  /// **'Live'**
  String get modelsTaskLive;

  /// No description provided for @modelsOrderHint.
  ///
  /// In en, this message translates to:
  /// **'order matters (#1 = default)'**
  String get modelsOrderHint;

  /// No description provided for @modelsAddButton.
  ///
  /// In en, this message translates to:
  /// **'Add'**
  String get modelsAddButton;

  /// No description provided for @modelsTaskEmpty.
  ///
  /// In en, this message translates to:
  /// **'No preferred models for this task yet.\nClick Add or star any model from the chat picker.'**
  String get modelsTaskEmpty;

  /// No description provided for @modelsDefaultBadge.
  ///
  /// In en, this message translates to:
  /// **'Default'**
  String get modelsDefaultBadge;

  /// No description provided for @modelsManualIdHint.
  ///
  /// In en, this message translates to:
  /// **'Or enter a model ID manually (e.g. openai/gpt-4o)...'**
  String get modelsManualIdHint;
}

class _AppLocalizationsDelegate
    extends LocalizationsDelegate<AppLocalizations> {
  const _AppLocalizationsDelegate();

  @override
  Future<AppLocalizations> load(Locale locale) {
    return SynchronousFuture<AppLocalizations>(lookupAppLocalizations(locale));
  }

  @override
  bool isSupported(Locale locale) =>
      <String>['en', 'fr'].contains(locale.languageCode);

  @override
  bool shouldReload(_AppLocalizationsDelegate old) => false;
}

AppLocalizations lookupAppLocalizations(Locale locale) {
  // Lookup logic when only language code is specified.
  switch (locale.languageCode) {
    case 'en':
      return AppLocalizationsEn();
    case 'fr':
      return AppLocalizationsFr();
  }

  throw FlutterError(
    'AppLocalizations.delegate failed to load unsupported locale "$locale". This is likely '
    'an issue with the localizations generation tool. Please file an issue '
    'on GitHub with a reproducible sample app and the gen-l10n configuration '
    'that was used.',
  );
}
