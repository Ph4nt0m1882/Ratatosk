// GENERATED helper wrapping AppLocalizationsEn with runtime JSON overrides.
import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';

import '../../l10n/app_localizations.dart';
import '../../l10n/app_localizations_en.dart';
import 'locale_controller.dart';

/// Runtime localization layer backed by compiled English (`AppLocalizationsEn`)
/// as instant offline fallback, overridden by any downloaded JSON language pack.
class DynamicAppLocalizations extends AppLocalizationsEn {
  DynamicAppLocalizations(super.locale, this._overrides);

  final Map<String, String> _overrides;

  String _tr(String key, String fallback) {
    final v = _overrides[key];
    return (v != null && v.isNotEmpty) ? v : fallback;
  }

  @override
  String get appTitle => _tr('appTitle', super.appTitle);
  @override
  String get appTagline => _tr('appTagline', super.appTagline);
  @override
  String get sidebarSubtitle => _tr('sidebarSubtitle', super.sidebarSubtitle);
  @override
  String get sidebarCollapseTooltip => _tr('sidebarCollapseTooltip', super.sidebarCollapseTooltip);
  @override
  String get sidebarExpandTooltip => _tr('sidebarExpandTooltip', super.sidebarExpandTooltip);
  @override
  String get sidebarNewChat => _tr('sidebarNewChat', super.sidebarNewChat);
  @override
  String get sidebarMyChats => _tr('sidebarMyChats', super.sidebarMyChats);
  @override
  String get sidebarEmptyChats => _tr('sidebarEmptyChats', super.sidebarEmptyChats);
  @override
  String get sidebarRoleAdmin => _tr('sidebarRoleAdmin', super.sidebarRoleAdmin);
  @override
  String get sidebarRoleMember => _tr('sidebarRoleMember', super.sidebarRoleMember);
  @override
  String get sidebarOpenSettings => _tr('sidebarOpenSettings', super.sidebarOpenSettings);
  @override
  String get welcomeMorning => _tr('welcomeMorning', super.welcomeMorning);
  @override
  String get welcomeAfternoon => _tr('welcomeAfternoon', super.welcomeAfternoon);
  @override
  String get welcomeEvening => _tr('welcomeEvening', super.welcomeEvening);
  @override
  String get welcomeSubtitle => _tr('welcomeSubtitle', super.welcomeSubtitle);
  @override
  String get composerPlaceholder => _tr('composerPlaceholder', super.composerPlaceholder);
  @override
  String get hubDrawTitle => _tr('hubDrawTitle', super.hubDrawTitle);
  @override
  String get hubDrawSubtitle => _tr('hubDrawSubtitle', super.hubDrawSubtitle);
  @override
  String get hubExploreTitle => _tr('hubExploreTitle', super.hubExploreTitle);
  @override
  String get hubExploreSubtitle => _tr('hubExploreSubtitle', super.hubExploreSubtitle);
  @override
  String get hubLearnTitle => _tr('hubLearnTitle', super.hubLearnTitle);
  @override
  String get hubLearnSubtitle => _tr('hubLearnSubtitle', super.hubLearnSubtitle);
  @override
  String get hubPlayTitle => _tr('hubPlayTitle', super.hubPlayTitle);
  @override
  String get hubPlaySubtitle => _tr('hubPlaySubtitle', super.hubPlaySubtitle);
  @override
  String get backToHome => _tr('backToHome', super.backToHome);
  @override
  String get settingsTitle => _tr('settingsTitle', super.settingsTitle);
  @override
  String get settingsAccountCards => _tr('settingsAccountCards', super.settingsAccountCards);
  @override
  String get settingsCustomizations => _tr('settingsCustomizations', super.settingsCustomizations);
  @override
  String get settingsModules => _tr('settingsModules', super.settingsModules);
  @override
  String get settingsAppearance => _tr('settingsAppearance', super.settingsAppearance);
  @override
  String get settingsAdmin => _tr('settingsAdmin', super.settingsAdmin);
  @override
  String get settingsAbout => _tr('settingsAbout', super.settingsAbout);
  @override
  String get navChat => _tr('navChat', super.navChat);
  @override
  String get navAppearance => _tr('navAppearance', super.navAppearance);
  @override
  String get navAbout => _tr('navAbout', super.navAbout);
  @override
  String get cmdPaletteHint => _tr('cmdPaletteHint', super.cmdPaletteHint);
  @override
  String get cmdPaletteEmpty => _tr('cmdPaletteEmpty', super.cmdPaletteEmpty);
  @override
  String get cmdToggleLanguage => _tr('cmdToggleLanguage', super.cmdToggleLanguage);
  @override
  String get cmdOpenSettings => _tr('cmdOpenSettings', super.cmdOpenSettings);
  @override
  String get cmdOpenAppearance => _tr('cmdOpenAppearance', super.cmdOpenAppearance);
  @override
  String get cmdOpenAbout => _tr('cmdOpenAbout', super.cmdOpenAbout);
  @override
  String get cmdSplitPane => _tr('cmdSplitPane', super.cmdSplitPane);
  @override
  String get catNavigation => _tr('catNavigation', super.catNavigation);
  @override
  String get catAppearance => _tr('catAppearance', super.catAppearance);
  @override
  String get catWorkspace => _tr('catWorkspace', super.catWorkspace);
  @override
  String get catSystem => _tr('catSystem', super.catSystem);
  @override
  String get workspaceDetachTooltip => _tr('workspaceDetachTooltip', super.workspaceDetachTooltip);
  @override
  String get workspaceCloseTooltip => _tr('workspaceCloseTooltip', super.workspaceCloseTooltip);
  @override
  String get workspaceReattach => _tr('workspaceReattach', super.workspaceReattach);
  @override
  String get themeStudioTitle => _tr('themeStudioTitle', super.themeStudioTitle);
  @override
  String get themeStudioSubtitle => _tr('themeStudioSubtitle', super.themeStudioSubtitle);
  @override
  String get themeSectionSystem => _tr('themeSectionSystem', super.themeSectionSystem);
  @override
  String get themeSectionAccessibility => _tr('themeSectionAccessibility', super.themeSectionAccessibility);
  @override
  String get themeSectionCustom => _tr('themeSectionCustom', super.themeSectionCustom);
  @override
  String get themeCreateCustom => _tr('themeCreateCustom', super.themeCreateCustom);
  @override
  String get themeNameLabel => _tr('themeNameLabel', super.themeNameLabel);
  @override
  String get themeNameHint => _tr('themeNameHint', super.themeNameHint);
  @override
  String get themeDarkMode => _tr('themeDarkMode', super.themeDarkMode);
  @override
  String get themeAccentLabel => _tr('themeAccentLabel', super.themeAccentLabel);
  @override
  String get themeBackgroundLabel => _tr('themeBackgroundLabel', super.themeBackgroundLabel);
  @override
  String get themeSave => _tr('themeSave', super.themeSave);
  @override
  String get themeSaved => _tr('themeSaved', super.themeSaved);
  @override
  String get themeDelete => _tr('themeDelete', super.themeDelete);
  @override
  String get themeConfirmDelete => _tr('themeConfirmDelete', super.themeConfirmDelete);
  @override
  String get themeCancel => _tr('themeCancel', super.themeCancel);
  @override
  String get aboutSpecsHeading => _tr('aboutSpecsHeading', super.aboutSpecsHeading);
  @override
  String get aboutCreditsHeading => _tr('aboutCreditsHeading', super.aboutCreditsHeading);
  @override
  String get aboutSecretsLabel => _tr('aboutSecretsLabel', super.aboutSecretsLabel);
  @override
  String get tutoHowItWorks => _tr('tutoHowItWorks', super.tutoHowItWorks);
  @override
  String get tutoSpaceSummary => _tr('tutoSpaceSummary', super.tutoSpaceSummary);
  @override
  String get tutoWorkspaceStep1 => _tr('tutoWorkspaceStep1', super.tutoWorkspaceStep1);
  @override
  String get tutoWorkspaceStep2 => _tr('tutoWorkspaceStep2', super.tutoWorkspaceStep2);
  @override
  String get tutoWorkspaceStep3 => _tr('tutoWorkspaceStep3', super.tutoWorkspaceStep3);
  @override
  String get placeholderLotReady => _tr('placeholderLotReady', super.placeholderLotReady);
  @override
  String get actionOpenSplit => _tr('actionOpenSplit', super.actionOpenSplit);
  @override
  String get eggSquirrelTitle => _tr('eggSquirrelTitle', super.eggSquirrelTitle);
  @override
  String get eggSquirrelMessage => _tr('eggSquirrelMessage', super.eggSquirrelMessage);
  @override
  String get eggVersionTitle => _tr('eggVersionTitle', super.eggVersionTitle);
  @override
  String get eggVersionMessage => _tr('eggVersionMessage', super.eggVersionMessage);
  @override
  String get eggLoreTitle => _tr('eggLoreTitle', super.eggLoreTitle);
  @override
  String get eggLoreMessage => _tr('eggLoreMessage', super.eggLoreMessage);
  @override
  String get authPanelTitle => _tr('authPanelTitle', super.authPanelTitle);
  @override
  String get authServerOnline => _tr('authServerOnline', super.authServerOnline);
  @override
  String get authServerOffline => _tr('authServerOffline', super.authServerOffline);
  @override
  String get authServerUrlLabel => _tr('authServerUrlLabel', super.authServerUrlLabel);
  @override
  String get authTestConnection => _tr('authTestConnection', super.authTestConnection);
  @override
  String get authUsernameLabel => _tr('authUsernameLabel', super.authUsernameLabel);
  @override
  String get authPasswordLabel => _tr('authPasswordLabel', super.authPasswordLabel);
  @override
  String get authRememberMe => _tr('authRememberMe', super.authRememberMe);
  @override
  String get authSignInButton => _tr('authSignInButton', super.authSignInButton);
  @override
  String get authSignOutButton => _tr('authSignOutButton', super.authSignOutButton);
  @override
  String get authDisconnectedTitle => _tr('authDisconnectedTitle', super.authDisconnectedTitle);
  @override
  String get authTapToSignIn => _tr('authTapToSignIn', super.authTapToSignIn);
  @override
  String get chatNoModels => _tr('chatNoModels', super.chatNoModels);
  @override
  String get chatAttachTooltip => _tr('chatAttachTooltip', super.chatAttachTooltip);
  @override
  String get chatConnectPromptHint => _tr('chatConnectPromptHint', super.chatConnectPromptHint);
  @override
  String get chatStopTooltip => _tr('chatStopTooltip', super.chatStopTooltip);
  @override
  String get chatSendTooltip => _tr('chatSendTooltip', super.chatSendTooltip);
  @override
  String get chatSelectModel => _tr('chatSelectModel', super.chatSelectModel);
  @override
  String get chatOptionsButton => _tr('chatOptionsButton', super.chatOptionsButton);
  @override
  String get chatSearchOff => _tr('chatSearchOff', super.chatSearchOff);
  @override
  String get chatSearchStandard => _tr('chatSearchStandard', super.chatSearchStandard);
  @override
  String get chatSearchFull => _tr('chatSearchFull', super.chatSearchFull);
  @override
  String get chatHistoryEco => _tr('chatHistoryEco', super.chatHistoryEco);
  @override
  String get chatHistoryAuto => _tr('chatHistoryAuto', super.chatHistoryAuto);
  @override
  String get chatHistoryFull => _tr('chatHistoryFull', super.chatHistoryFull);
  @override
  String get chatHistoryNone => _tr('chatHistoryNone', super.chatHistoryNone);
  @override
  String get chatToolsLabel => _tr('chatToolsLabel', super.chatToolsLabel);
  @override
  String get chatTemperatureLabel => _tr('chatTemperatureLabel', super.chatTemperatureLabel);
  @override
  String get chatThinkingLive => _tr('chatThinkingLive', super.chatThinkingLive);
  @override
  String get chatThinkingDone => _tr('chatThinkingDone', super.chatThinkingDone);
  @override
  String get chatGenerating => _tr('chatGenerating', super.chatGenerating);
  @override
  String get chatCopy => _tr('chatCopy', super.chatCopy);
  @override
  String get chatCopied => _tr('chatCopied', super.chatCopied);
  @override
  String get chatHookApprove => _tr('chatHookApprove', super.chatHookApprove);
  @override
  String get chatHookDeny => _tr('chatHookDeny', super.chatHookDeny);
  @override
  String get chatHookApproved => _tr('chatHookApproved', super.chatHookApproved);
  @override
  String get chatHookDenied => _tr('chatHookDenied', super.chatHookDenied);
  @override
  String get chatLoading => _tr('chatLoading', super.chatLoading);
  @override
  String get chatFilterModelsHint => _tr('chatFilterModelsHint', super.chatFilterModelsHint);
  @override
  String get chatRefreshModelsTooltip => _tr('chatRefreshModelsTooltip', super.chatRefreshModelsTooltip);
  @override
  String get settingsModels => _tr('settingsModels', super.settingsModels);
  @override
  String get modelsPreferredSection => _tr('modelsPreferredSection', super.modelsPreferredSection);
  @override
  String get modelsManageYamlTooltip => _tr('modelsManageYamlTooltip', super.modelsManageYamlTooltip);
  @override
  String get modelsPreferredEmptyHint => _tr('modelsPreferredEmptyHint', super.modelsPreferredEmptyHint);
  @override
  String get modelsConfigureButton => _tr('modelsConfigureButton', super.modelsConfigureButton);
  @override
  String get modelsProvidersSection => _tr('modelsProvidersSection', super.modelsProvidersSection);
  @override
  String get modelsStatusDeprecated => _tr('modelsStatusDeprecated', super.modelsStatusDeprecated);
  @override
  String get modelsStatusRemoved => _tr('modelsStatusRemoved', super.modelsStatusRemoved);
  @override
  String get modelsPinFavoriteTooltip => _tr('modelsPinFavoriteTooltip', super.modelsPinFavoriteTooltip);
  @override
  String get modelsSettingsTitle => _tr('modelsSettingsTitle', super.modelsSettingsTitle);
  @override
  String get modelsSettingsSubtitle => _tr('modelsSettingsSubtitle', super.modelsSettingsSubtitle);
  @override
  String get modelsModeVisual => _tr('modelsModeVisual', super.modelsModeVisual);
  @override
  String get modelsModeYaml => _tr('modelsModeYaml', super.modelsModeYaml);
  @override
  String get modelsSyncToDbLabel => _tr('modelsSyncToDbLabel', super.modelsSyncToDbLabel);
  @override
  String get modelsSyncStateCloud => _tr('modelsSyncStateCloud', super.modelsSyncStateCloud);
  @override
  String get modelsSyncStateLocal => _tr('modelsSyncStateLocal', super.modelsSyncStateLocal);
  @override
  String get modelsSaveYaml => _tr('modelsSaveYaml', super.modelsSaveYaml);
  @override
  String get modelsTaskText => _tr('modelsTaskText', super.modelsTaskText);
  @override
  String get modelsTaskImage => _tr('modelsTaskImage', super.modelsTaskImage);
  @override
  String get modelsTaskEmbeddings => _tr('modelsTaskEmbeddings', super.modelsTaskEmbeddings);
  @override
  String get modelsTaskTts => _tr('modelsTaskTts', super.modelsTaskTts);
  @override
  String get modelsTaskStt => _tr('modelsTaskStt', super.modelsTaskStt);
  @override
  String get modelsTaskVideo => _tr('modelsTaskVideo', super.modelsTaskVideo);
  @override
  String get modelsTaskMusic => _tr('modelsTaskMusic', super.modelsTaskMusic);
  @override
  String get modelsTaskLive => _tr('modelsTaskLive', super.modelsTaskLive);
  @override
  String get modelsOrderHint => _tr('modelsOrderHint', super.modelsOrderHint);
  @override
  String get modelsAddButton => _tr('modelsAddButton', super.modelsAddButton);
  @override
  String get modelsTaskEmpty => _tr('modelsTaskEmpty', super.modelsTaskEmpty);
  @override
  String get modelsDefaultBadge => _tr('modelsDefaultBadge', super.modelsDefaultBadge);
  @override
  String get modelsManualIdHint => _tr('modelsManualIdHint', super.modelsManualIdHint);
}

class DynamicAppLocalizationsDelegate
    extends LocalizationsDelegate<AppLocalizations> {
  const DynamicAppLocalizationsDelegate(this.controller);

  final LocaleController controller;

  @override
  bool isSupported(Locale locale) => true;

  @override
  Future<AppLocalizations> load(Locale locale) {
    return SynchronousFuture<AppLocalizations>(
      DynamicAppLocalizations(
        controller.activeCode,
        controller.activeTranslations,
      ),
    );
  }

  @override
  bool shouldReload(covariant DynamicAppLocalizationsDelegate old) => true;
}
