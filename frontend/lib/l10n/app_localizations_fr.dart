// ignore: unused_import
import 'package:intl/intl.dart' as intl;

import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for French (`fr`).
class AppLocalizationsFr extends AppLocalizations {
  AppLocalizationsFr([String locale = 'fr']) : super(locale);

  @override
  String get appTitle => 'Ratatosk';

  @override
  String get appTagline =>
      'Orchestrateur IA universel, open source et auto-hébergé';

  @override
  String get sidebarSubtitle => 'Carnet d\'échanges';

  @override
  String get sidebarCollapseTooltip => 'Replier le carnet';

  @override
  String get sidebarExpandTooltip => 'Afficher le carnet';

  @override
  String get sidebarNewChat => 'Nouvelle discussion';

  @override
  String get sidebarMyChats => 'Mes discussions';

  @override
  String get sidebarEmptyChats =>
      'Aucune discussion pour le moment.\nPose une question ou choisis un univers !';

  @override
  String get sidebarRoleAdmin => 'Gardien (Admin)';

  @override
  String get sidebarRoleMember => 'Explorateur';

  @override
  String get sidebarOpenSettings => 'Réglages';

  @override
  String get welcomeMorning => 'Bonjour !';

  @override
  String get welcomeAfternoon => 'Bon après-midi !';

  @override
  String get welcomeEvening => 'Bonsoir !';

  @override
  String get welcomeSubtitle =>
      'Que souhaite-t-on découvrir, apprendre, créer ou explorer aujourd\'hui ?';

  @override
  String get composerPlaceholder =>
      'Écrire un message, une /commande ou une @rule...';

  @override
  String get hubDrawTitle => 'Imaginer un dessin';

  @override
  String get hubDrawSubtitle =>
      'Atelier dédié de création, retouche et manipulation d\'images & médias';

  @override
  String get hubExploreTitle => 'Explorer le monde';

  @override
  String get hubExploreSubtitle =>
      'Carte d\'actualités interactive, recherches profondes et suivi de passions';

  @override
  String get hubLearnTitle => 'Apprendre & Rédiger';

  @override
  String get hubLearnSubtitle =>
      'Studio façon NotebookLM relié à tes documents RAG : cours, synthèses et récits';

  @override
  String get hubPlayTitle => 'Jouer';

  @override
  String get hubPlaySubtitle =>
      'Tamagotchi IA, donjons aléatoires, énigmes façon Layton et mods communautaires';

  @override
  String get backToHome => 'Retour à l\'accueil';

  @override
  String get settingsTitle => 'Réglages & Atelier';

  @override
  String get settingsAccountCards => 'Compte, Cartes API & Coûts';

  @override
  String get settingsCustomizations =>
      'Atelier IA (Persona, Rules, Skills, Hooks)';

  @override
  String get settingsModules => 'Modules & Connecteurs';

  @override
  String get settingsAppearance => 'Apparence & Accessibilité';

  @override
  String get settingsAdmin => 'Serveur, Gouvernance & Docker';

  @override
  String get settingsAbout => 'À propos & Crédits Open Source';

  @override
  String get navChat => 'Accueil & Chat';

  @override
  String get navAppearance => 'Apparence';

  @override
  String get navAbout => 'À propos & Crédits';

  @override
  String get cmdPaletteHint => 'Taper une commande ou rechercher... (Ctrl+K)';

  @override
  String get cmdPaletteEmpty => 'Aucune commande correspondante.';

  @override
  String get cmdToggleLanguage => 'Changer de langue (FR / EN)';

  @override
  String get cmdOpenSettings => 'Ouvrir les réglages';

  @override
  String get cmdOpenAppearance => 'Ouvrir le studio de thèmes';

  @override
  String get cmdOpenAbout => 'Ouvrir À propos & Crédits';

  @override
  String get cmdSplitPane => 'Ouvrir côte à côte :';

  @override
  String get catNavigation => 'Univers';

  @override
  String get catAppearance => 'Apparence';

  @override
  String get catWorkspace => 'Espace de travail';

  @override
  String get catSystem => 'Système';

  @override
  String get workspaceDetachTooltip => 'Détacher dans une nouvelle fenêtre';

  @override
  String get workspaceCloseTooltip => 'Fermer le panneau';

  @override
  String get workspaceReattach => 'Rattacher';

  @override
  String get themeStudioTitle => 'Apparence & Thèmes';

  @override
  String get themeStudioSubtitle =>
      '6 thèmes intégrés, 4 palettes daltonisme et tes thèmes personnalisés.';

  @override
  String get themeSectionSystem => 'Thèmes Système & Univers (6)';

  @override
  String get themeSectionAccessibility => 'Accessibilité Daltonisme (4)';

  @override
  String get themeSectionCustom => 'Thèmes personnalisés';

  @override
  String get themeCreateCustom => 'Créer un thème personnalisé';

  @override
  String get themeNameLabel => 'Nom du thème';

  @override
  String get themeNameHint => 'ex. Crépuscule Nordique';

  @override
  String get themeDarkMode => 'Palette sombre';

  @override
  String get themeAccentLabel => 'Couleur d\'accent';

  @override
  String get themeBackgroundLabel => 'Arrière-plan';

  @override
  String get themeSave => 'Enregistrer le thème';

  @override
  String get themeSaved => 'Enregistré';

  @override
  String get themeDelete => 'Supprimer';

  @override
  String get themeConfirmDelete => 'Confirmer ?';

  @override
  String get themeCancel => 'Annuler';

  @override
  String get aboutSpecsHeading => 'Spécifications techniques';

  @override
  String get aboutCreditsHeading => 'Crédits Open Source & remerciements';

  @override
  String get aboutSecretsLabel => 'Petits secrets trouvés';

  @override
  String get tutoHowItWorks => 'Comment fonctionne cet univers ?';

  @override
  String get tutoSpaceSummary =>
      'Chaque case de l\'accueil est un véritable espace interactif intégré à Ratatosk (pas un simple exemple de prompt). Tu peux même l\'ouvrir à côté de ta discussion.';

  @override
  String get tutoWorkspaceStep1 =>
      'Clique sur une des 4 cases pour entrer dans son atelier dédié.';

  @override
  String get tutoWorkspaceStep2 =>
      'Utilise l\'icône scinder sur une case pour la garder ouverte à côté du chat.';

  @override
  String get tutoWorkspaceStep3 =>
      'Ouvre les Réglages (en bas à gauche) pour les thèmes, cartes API, skills ou le serveur.';

  @override
  String get placeholderLotReady =>
      'Socle de cet univers prêt — il sera branché à ses routes backend lors de son lot dédié.';

  @override
  String get actionOpenSplit => 'Ouvrir à côté';

  @override
  String get eggSquirrelTitle => 'Messager d\'Yggdrasil';

  @override
  String get eggSquirrelMessage =>
      'Ratatosk s\'élance à travers Yggdrasil — 0 frame perdue !';

  @override
  String get eggVersionTitle => 'Artisanat Open Source';

  @override
  String get eggVersionMessage =>
      'Conçu sans surcharge Material générique et dans le respect total de ta RAM.';

  @override
  String get eggLoreTitle => 'Entre l\'Aigle et le Dragon';

  @override
  String get eggLoreMessage =>
      'Commande secrète débloquée : Yggdrasil veille sur Nidhogg.';

  @override
  String get authPanelTitle => 'Connexion au serveur Ratatosk';

  @override
  String get authServerOnline => 'Serveur en ligne';

  @override
  String get authServerOffline => 'Serveur hors ligne';

  @override
  String get authServerUrlLabel => 'Adresse du serveur';

  @override
  String get authTestConnection => 'Tester';

  @override
  String get authUsernameLabel => 'Identifiant';

  @override
  String get authPasswordLabel => 'Mot de passe';

  @override
  String get authRememberMe => 'Rester connecté';

  @override
  String get authSignInButton => 'Se connecter';

  @override
  String get authSignOutButton => 'Se déconnecter';

  @override
  String get authDisconnectedTitle => 'Non connecté';

  @override
  String get authTapToSignIn => 'Cliquer pour se connecter';

  @override
  String get chatNoModels => 'Aucun modèle disponible';

  @override
  String get chatAttachTooltip => 'Joindre un fichier';

  @override
  String get chatConnectPromptHint =>
      'Connecte-toi à ton serveur pour démarrer la discussion...';

  @override
  String get chatStopTooltip => 'Arrêter la réponse';

  @override
  String get chatSendTooltip => 'Envoyer le message';

  @override
  String get chatSelectModel => 'Choisir un modèle';

  @override
  String get chatOptionsButton => 'Options';

  @override
  String get chatSearchOff => 'Sans web';

  @override
  String get chatSearchStandard => 'Web';

  @override
  String get chatSearchFull => 'Web complet';

  @override
  String get chatHistoryEco => 'Éco';

  @override
  String get chatHistoryAuto => 'Auto';

  @override
  String get chatHistoryFull => 'Complet';

  @override
  String get chatHistoryNone => 'Aucun';

  @override
  String get chatToolsLabel => 'Outils intégrés';

  @override
  String get chatTemperatureLabel => 'Température';

  @override
  String get chatThinkingLive => 'Réflexion en cours';

  @override
  String get chatThinkingDone => 'Réflexion';

  @override
  String get chatGenerating => 'Ratatosk réfléchit...';

  @override
  String get chatCopy => 'Copier';

  @override
  String get chatCopied => 'Copié';

  @override
  String get chatHookApprove => 'Autoriser';

  @override
  String get chatHookDeny => 'Refuser';

  @override
  String get chatHookApproved => 'Autorisé';

  @override
  String get chatHookDenied => 'Refusé';

  @override
  String get chatLoading => 'Chargement de la discussion...';

  @override
  String get chatFilterModelsHint => 'Filtrer les modèles...';

  @override
  String get chatRefreshModelsTooltip => 'Actualiser les modèles et tarifs';

  @override
  String get settingsModels => 'Modèles & model.yaml';

  @override
  String get modelsPreferredSection => 'Modèles préférés (model.yaml)';

  @override
  String get modelsManageYamlTooltip =>
      'Configurer model.yaml dans les réglages';

  @override
  String get modelsPreferredEmptyHint => 'Aucun modèle favori configuré.';

  @override
  String get modelsConfigureButton => 'Configurer';

  @override
  String get modelsProvidersSection => 'Par provider';

  @override
  String get modelsStatusDeprecated => 'Modèle déprécié — bientôt retiré';

  @override
  String get modelsStatusRemoved =>
      'Modèle retiré ou indisponible (conservé dans model.yaml)';

  @override
  String get modelsPinFavoriteTooltip => 'Épingler / retirer de model.yaml';

  @override
  String get modelsSettingsTitle => 'Modèles préférés & model.yaml';

  @override
  String get modelsSettingsSubtitle =>
      'Choisis tes modèles préférés par tâche, tous providers confondus. L\'ordre est conservé et aucun modèle n\'est supprimé automatiquement.';

  @override
  String get modelsModeVisual => 'Visuel';

  @override
  String get modelsModeYaml => 'YAML brut';

  @override
  String get modelsSyncToDbLabel =>
      'Synchroniser model.yaml sur la base de données';

  @override
  String get modelsSyncStateCloud => 'Synchronisé (BDD)';

  @override
  String get modelsSyncStateLocal => 'Local uniquement';

  @override
  String get modelsSaveYaml => 'Enregistrer model.yaml';

  @override
  String get modelsTaskText => 'Texte & Chat';

  @override
  String get modelsTaskImage => 'Images';

  @override
  String get modelsTaskEmbeddings => 'Embeddings (RAG)';

  @override
  String get modelsTaskTts => 'Voix (TTS)';

  @override
  String get modelsTaskStt => 'Transcription (STT)';

  @override
  String get modelsTaskVideo => 'Vidéo';

  @override
  String get modelsTaskMusic => 'Musique';

  @override
  String get modelsTaskLive => 'Temps réel';

  @override
  String get modelsOrderHint => 'l\'ordre compte (#1 = par défaut)';

  @override
  String get modelsAddButton => 'Ajouter';

  @override
  String get modelsTaskEmpty =>
      'Aucun modèle favori pour cette tâche.\nClique sur Ajouter ou épingle un modèle depuis le chat.';

  @override
  String get modelsDefaultBadge => 'Par défaut';

  @override
  String get modelsManualIdHint =>
      'Ou saisir un identifiant (ex. openai/gpt-4o)...';
}
