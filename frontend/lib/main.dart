import 'package:material_ui/material_ui.dart';

import 'app/ratatosk_app.dart';
import 'core/l10n/locale_controller.dart';
import 'design_system/design_system.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();

  final themeController = ThemeController();
  final localeController = LocaleController();
  final easterEggs = EasterEggRegistry(
    eggs: const [
      EasterEggSpec(
        id: 'egg_squirrel',
        title: 'Messager d\'Yggdrasil',
        message: 'Ratatosk s\'élance à travers Yggdrasil — 0 frame perdue !',
      ),
      EasterEggSpec(
        id: 'egg_version',
        title: 'Artisanat Open Source',
        message: 'Conçu sans surcharge Material générique et dans le respect de ta RAM.',
      ),
      EasterEggSpec(
        id: 'egg_lore',
        title: 'Entre l\'Aigle et le Dragon',
        message: 'Commande secrète débloquée : Yggdrasil veille sur Nidhogg.',
      ),
    ],
  );

  await Future.wait([
    themeController.initialize(),
    localeController.initialize(),
    easterEggs.initialize(),
  ]);

  runApp(
    RatatoskApp(
      themeController: themeController,
      localeController: localeController,
      easterEggs: easterEggs,
      autoRestoreSession: true,
      persistModelPreferencesToDisk: true,
    ),
  );
}
