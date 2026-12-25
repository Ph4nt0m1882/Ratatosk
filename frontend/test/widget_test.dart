import 'dart:io';

import 'package:flutter/gestures.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:ratatosk_frontend/app/ratatosk_app.dart';
import 'package:ratatosk_frontend/app/widgets/ratatosk_brand_mark.dart';
import 'package:ratatosk_frontend/core/commands/command_registry.dart';
import 'package:ratatosk_frontend/core/network/ratatosk_api_client.dart';
import 'package:ratatosk_frontend/design_system/design_system.dart';
import 'package:ratatosk_frontend/features/home/widgets/concept_hub_card.dart';
import 'package:ratatosk_frontend/widgets/animated_ratatosk.dart';

import 'test_locale_helper.dart';

void main() {
  setUpAll(() {
    final rawSvg = File('assets/brandings/ratatosk.svg').readAsStringSync();
    RatatoskMesh.cacheSvgString('assets/brandings/ratatosk.svg', rawSvg);

    const idlePath = 'assets/icones/universes/gamepad_idle.avsvg.json';
    DsVectorAnimData.cacheJsonString(idlePath, File(idlePath).readAsStringSync());
  });

  setUp(() {
    SharedPreferences.setMockInitialValues({});
  });

  test('Theme matrix provides 6 system + 4 accessibility themes and de-Materialized splash', () {
    expect(AppThemeSpec.builtInSystemThemes.length, 6);
    expect(AppThemeSpec.builtInAccessibilityThemes.length, 4);

    final ygg = AppThemeSpec.builtInSystemThemes.firstWhere((t) => t.id == 'yggdrasil');
    final roundtrip = AppThemeSpec.fromJson(ygg.toJson());
    expect(roundtrip.id, ygg.id);
    expect(roundtrip.watermarkAsset, 'assets/images/yggdrasil.webp');
    expect(ygg.toThemeData().splashFactory, NoSplash.splashFactory);
  });

  test('CommandRegistry enforces Elephant/Kornak visibility and anti-loop guard', () async {
    final reg = CommandRegistry(maxExecutionDepth: 2);
    var calls = 0;

    reg.registerAll([
      AppCommand(
        id: 'nav.chat',
        title: 'Chat',
        category: 'Nav',
        icon: Icons.chat,
        visibility: CommandVisibility.exposed,
        handler: (_) => ++calls,
      ),
      AppCommand(
        id: 'ui.theme.set',
        title: 'Set theme',
        category: 'UI',
        icon: Icons.palette,
        visibility: CommandVisibility.kornak,
        handler: (_) => ++calls,
      ),
      AppCommand(
        id: 'app.quit',
        title: 'Quit',
        category: 'Sys',
        icon: Icons.close,
        visibility: CommandVisibility.locked,
        handler: (_) => ++calls,
      ),
      AppCommand(
        id: 'loop.self',
        title: 'Loop',
        category: 'Test',
        icon: Icons.loop,
        visibility: CommandVisibility.exposed,
        handler: (_) => reg.execute('loop.self', actor: CommandActor.ai),
      ),
    ]);

    expect(reg.listForAi().map((c) => c.id), contains('nav.chat'));
    expect(reg.listForAi().map((c) => c.id), isNot(contains('ui.theme.set')));

    expect(
      () => reg.execute('ui.theme.set', actor: CommandActor.ai),
      throwsA(isA<CommandExecutionException>()),
    );
    await reg.execute(
      'ui.theme.set',
      actor: CommandActor.ai,
      unlockedKornakIds: const {'ui.theme.set'},
    );
    expect(calls, 1);

    expect(
      () => reg.execute('app.quit', actor: CommandActor.ai),
      throwsA(isA<CommandExecutionException>()),
    );
    expect(
      () => reg.execute('loop.self', actor: CommandActor.ai),
      throwsA(isA<CommandExecutionException>()),
    );
  });

  test('WorkspaceDockController supports split, swap, detach and reattach', () {
    final dock = WorkspaceDockController(initialPaneIds: const ['chat']);
    dock.openPane('learn', split: true);
    expect(dock.openPaneIds, ['chat', 'learn']);

    dock.swapPanes('chat', 'learn');
    expect(dock.openPaneIds, ['learn', 'chat']);

    dock.markDetached('learn');
    expect(dock.detachedPaneIds, contains('learn'));
    expect(dock.openPaneIds, ['chat']);

    dock.reattachPane('learn');
    expect(dock.detachedPaneIds, isEmpty);
    expect(dock.openPaneIds, containsAll(['chat', 'learn']));
  });

  test('FrameBatchedStringNotifier batches chunks smoothly', () async {
    final notifier = FrameBatchedStringNotifier();
    var notifications = 0;
    notifier.addListener(() => notifications++);

    notifier.append('Hel');
    notifier.append('lo ');
    notifier.append('world');
    expect(notifications, 0);

    notifier.flush();
    expect(notifier.value, 'Hello world');
    expect(notifications, 1);
    notifier.dispose();
  });

  testWidgets('DsInlineConfirmButton confirms in-place on second tap without modal', (tester) async {
    var confirmed = false;
    await tester.pumpWidget(
      MaterialApp(
        theme: AppThemeSpec.builtInSystemThemes.last.toThemeData(),
        home: Scaffold(
          body: Center(
            child: DsInlineConfirmButton(
              label: 'Delete',
              confirmLabel: 'Confirm?',
              onConfirmed: () => confirmed = true,
            ),
          ),
        ),
      ),
    );

    expect(find.text('Delete'), findsOneWidget);
    await tester.tap(find.text('Delete'));
    await tester.pump();
    expect(confirmed, isFalse);
    expect(find.text('Confirm?'), findsOneWidget);

    await tester.tap(find.text('Confirm?'));
    await tester.pump();
    expect(confirmed, isTrue);
  });

  testWidgets('RatatoskApp renders calm notebook sidebar, 4 concept cards, and Settings Hub', (tester) async {
    tester.view.physicalSize = const Size(1280, 860);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);

    final themeCtrl = ThemeController();
    final localeCtrl = createTestGithubLocaleController();
    await localeCtrl.setLocaleByCode('fr');
    final eggs = EasterEggRegistry(
      eggs: const [
        EasterEggSpec(id: 'egg_lore', title: 'Lore', message: 'Secret'),
      ],
    );

    await tester.pumpWidget(
      RatatoskApp(
        themeController: themeCtrl,
        localeController: localeCtrl,
        easterEggs: eggs,
      ),
    );
    await tester.pumpAndSettle();

    // Home displays notebook sidebar + the 4 integrated universe concept cards
    expect(find.text('Nouvelle discussion'), findsOneWidget);
    expect(find.text('Imaginer un dessin'), findsOneWidget);
    expect(find.text('Explorer le monde'), findsOneWidget);
    expect(find.text('Apprendre & Rédiger'), findsOneWidget);
    expect(find.text('Jouer'), findsOneWidget);

    // Open and close Command Palette while moving pointer (regression test for hitTest during reveal)
    final mouse = await tester.createGesture(kind: PointerDeviceKind.mouse);
    await mouse.addPointer(location: const Offset(640, 120));
    addTearDown(mouse.removePointer);

    await tester.tap(find.text('Ctrl+K'));
    await tester.pump(const Duration(milliseconds: 16));
    await mouse.moveTo(const Offset(640, 140));
    await tester.pumpAndSettle();
    expect(find.byIcon(Icons.terminal_rounded), findsOneWidget);

    await tester.tap(find.text('Ctrl+K'));
    await tester.pump(const Duration(milliseconds: 16));
    await mouse.moveTo(const Offset(640, 110));
    await tester.pumpAndSettle();

    // Clicking a concept card enters its integrated space
    await tester.tap(find.text('Apprendre & Rédiger'));
    await tester.pumpAndSettle();
    expect(find.text('Retour à l\'accueil'), findsOneWidget);

    // Open unified Settings Hub from user capsule tune icon (expands organically from button)
    await tester.tap(find.byIcon(Icons.tune_rounded).first);
    await tester.pump(const Duration(milliseconds: 90));
    await tester.pumpAndSettle();
    expect(find.text('Yggdrasil'), findsOneWidget);
    expect(find.text('Nidhogg'), findsOneWidget);
    expect(find.text('Protanopie'), findsOneWidget);

    // Switch to About & Open Source Credits inside Settings Hub
    await tester.tap(find.text('À propos & Crédits Open Source'));
    await tester.pumpAndSettle();
    expect(find.text('Flutter & Dart'), findsOneWidget);

    // Tapping the Réglages button again retracts Settings smoothly back into the button
    await tester.tap(find.byIcon(Icons.tune_rounded).first);
    await tester.pump(const Duration(milliseconds: 90));
    await tester.pumpAndSettle();
    expect(find.text('Protanopie'), findsNothing);
  });

  testWidgets('AnimatedRatatosk parses ratatosk.svg mesh and awakens on 3 rapid clicks', (tester) async {
    final mesh = RatatoskMesh.peekCached('assets/brandings/ratatosk.svg')!;
    expect(mesh.polygonCount, greaterThan(90));

    var secretTriggered = 0;
    await tester.pumpWidget(
      MaterialApp(
        theme: AppThemeSpec.builtInSystemThemes.last.toThemeData(),
        home: Scaffold(
          body: Center(
            child: RatatoskBrandMark(
              size: 64,
              framed: false,
              runDuration: const Duration(milliseconds: 300),
              onSecretUnlocked: () => secretTriggered++,
            ),
          ),
        ),
      ),
    );

    expect(find.byType(AnimatedRatatosk), findsNothing);

    // 3 rapid clicks trigger the skeletal gallop + Easter egg callback
    final brandFinder = find.byType(RatatoskBrandMark);
    await tester.tap(brandFinder);
    await tester.pump(const Duration(milliseconds: 60));
    await tester.tap(brandFinder);
    await tester.pump(const Duration(milliseconds: 60));
    await tester.tap(brandFinder);
    await tester.pump(const Duration(milliseconds: 60));

    expect(secretTriggered, 1);
    expect(find.byType(AnimatedRatatosk), findsOneWidget);

    // Advance past runDuration + smooth deceleration back to resting pose
    await tester.pump(const Duration(milliseconds: 350));
    await tester.pumpAndSettle();
  });

  testWidgets('DsVectorAnim parses .avsvg.json pack and applies theme recoloring', (tester) async {
    const samplePack =
        '{"version":1,"viewBox":100,"fps":16,"frames":['
        '{"paths":[{"d":"M 10 10 L 90 10 L 50 90 Z","fill":"#808080","luma":0.5}]},'
        '{"paths":[{"d":"M 15 15 L 85 15 L 50 85 Z","fill":"#d0d0d0","luma":0.82}]}'
        ']}';
    final data = DsVectorAnimData.cacheJsonString('test_pad.avsvg.json', samplePack);
    expect(data.frames.length, 2);
    expect(data.frames.first.facets.length, 1);

    final palette = DsLowPolyPalette.fromAccent(
      const Color(0xFF8B5CF6),
      isDark: true,
    );
    expect(palette.mapLuminance(0.5), const Color(0xFF8B5CF6));

    await tester.pumpWidget(
      MaterialApp(
        theme: AppThemeSpec.builtInSystemThemes.last.toThemeData(),
        home: Scaffold(
          body: Center(
            child: DsVectorAnim(
              assetPath: 'test_pad.avsvg.json',
              size: 48,
              playing: false,
              palette: palette,
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.byType(DsVectorAnim), findsOneWidget);

    // Verify real binary gamepad_idle pack has 1 crisp spline silhouette + 3 native holes
    final realPad = DsVectorAnimData.peekCached(
      'assets/icones/universes/gamepad_idle.avsvg.json',
    )!;
    expect(realPad.monochrome, isTrue);
    expect(realPad.holes.length, 3);
    expect(realPad.frames.first.facets.length, 1);

    final leadingLPack = DsVectorAnimData.fromJsonString(
      '{"version":1,"viewBox":512,"fps":0,"frames":[{"paths":[{"d":"L200,200l50,0l0,50Z","fill":"#808080","luma":0.5}]}]}',
    );
    final bounds = leadingLPack.frames.first.facets.first.path.getBounds();
    expect(bounds.left, closeTo(200.0, 0.1));
    expect(bounds.top, closeTo(200.0, 0.1));
  });

  testWidgets('GamepadEmblem plays Mario Ground Pound naturally and supports 2nd-click skip', (tester) async {
    var portalDives = 0;
    await tester.pumpWidget(
      MaterialApp(
        theme: AppThemeSpec.builtInSystemThemes.last.toThemeData(),
        home: Scaffold(
          body: Center(
            child: SizedBox(
              width: 340,
              child: ConceptHubCard(
                concept: const UniverseConceptSpec(
                  id: 'play',
                  icon: Icons.sports_esports_rounded,
                  accentColor: Color(0xFF8B5CF6),
                  title: 'Jouer',
                  subtitle: 'Jeux IA',
                  vectorAsset: 'assets/icones/universes/gamepad_idle.avsvg.json',
                  emblemKind: UniverseEmblemKind.gamepad,
                ),
                splitTooltip: 'Split',
                onTap: () {},
                onSplit: () {},
                onPortalDiveReady: () => portalDives++,
              ),
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    // 1st click starts 5-beat Mario Ground Pound (~880ms)
    await tester.tap(find.text('Jouer'));
    await tester.pump(const Duration(milliseconds: 200));
    expect(portalDives, 0);

    // 2nd click mid-jump snaps back to center and fires portal dive immediately
    await tester.tap(find.text('Jouer'));
    await tester.pumpAndSettle();
    expect(portalDives, 1);

    // Natural full completion also triggers portal dive cleanly at landing
    await tester.tap(find.text('Jouer'));
    await tester.pump(const Duration(milliseconds: 950));
    await tester.pumpAndSettle();
    expect(portalDives, 2);
  });

  testWidgets('GlobeEmblem spins in 3D and triggers continent portal dive on completion or 2nd click', (tester) async {
    var portalDives = 0;
    await tester.pumpWidget(
      MaterialApp(
        theme: AppThemeSpec.builtInSystemThemes.last.toThemeData(),
        home: Scaffold(
          body: Center(
            child: SizedBox(
              width: 340,
              child: ConceptHubCard(
                concept: const UniverseConceptSpec(
                  id: 'explore',
                  icon: Icons.public_rounded,
                  accentColor: Color(0xFF0EA5E9),
                  title: 'Explorer le monde',
                  subtitle: 'Carte interactive',
                  emblemKind: UniverseEmblemKind.globe,
                ),
                splitTooltip: 'Split',
                onTap: () {},
                onSplit: () {},
                onPortalDiveReady: () => portalDives++,
              ),
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    // 1st click starts spin-to-Africa (~720ms)
    await tester.tap(find.text('Explorer le monde'));
    await tester.pump(const Duration(milliseconds: 160));
    expect(portalDives, 0);

    // 2nd click mid-spin skips directly into continent portal dive
    await tester.tap(find.text('Explorer le monde'));
    await tester.pumpAndSettle();
    expect(portalDives, 1);

    // Natural full spin completes and triggers continent portal dive
    await tester.tap(find.text('Explorer le monde'));
    await tester.pump(const Duration(milliseconds: 800));
    await tester.pumpAndSettle();
    expect(portalDives, 2);
  });

  testWidgets('BookEmblem turns pages in 2.5D and triggers open-page portal dive', (tester) async {
    var portalDives = 0;
    await tester.pumpWidget(
      MaterialApp(
        theme: AppThemeSpec.builtInSystemThemes.last.toThemeData(),
        home: Scaffold(
          body: Center(
            child: SizedBox(
              width: 340,
              child: ConceptHubCard(
                concept: const UniverseConceptSpec(
                  id: 'learn',
                  icon: Icons.menu_book_rounded,
                  accentColor: Color(0xFF10B981),
                  title: 'Apprendre & Rédiger',
                  subtitle: 'Carnet RAG',
                  emblemKind: UniverseEmblemKind.book,
                ),
                splitTooltip: 'Split',
                onTap: () {},
                onSplit: () {},
                onPortalDiveReady: () => portalDives++,
              ),
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    // 1st click starts rapid 2-page flip (~620ms)
    await tester.tap(find.text('Apprendre & Rédiger'));
    await tester.pump(const Duration(milliseconds: 140));
    expect(portalDives, 0);

    // 2nd click mid-flip skips directly into the open-page portal dive
    await tester.tap(find.text('Apprendre & Rédiger'));
    await tester.pumpAndSettle();
    expect(portalDives, 1);

    // Natural completion triggers portal dive cleanly
    await tester.tap(find.text('Apprendre & Rédiger'));
    await tester.pump(const Duration(milliseconds: 700));
    await tester.pumpAndSettle();
    expect(portalDives, 2);
  });

  testWidgets('BrushEmblem sketches on hover and triggers screen-paint reveal on click', (tester) async {
    var paintReveals = 0;
    await tester.pumpWidget(
      MaterialApp(
        theme: AppThemeSpec.builtInSystemThemes.last.toThemeData(),
        home: Scaffold(
          body: Center(
            child: SizedBox(
              width: 340,
              child: ConceptHubCard(
                concept: const UniverseConceptSpec(
                  id: 'draw',
                  icon: Icons.brush_rounded,
                  accentColor: Color(0xFFF59E0B),
                  title: 'Imaginer un dessin',
                  subtitle: 'Atelier visuel',
                  emblemKind: UniverseEmblemKind.brush,
                ),
                splitTooltip: 'Split',
                onTap: () {},
                onSplit: () {},
                onPortalDiveReady: () => paintReveals++,
              ),
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    // 1st click starts quick dip wind-up (~280ms)
    await tester.tap(find.text('Imaginer un dessin'));
    await tester.pump(const Duration(milliseconds: 100));
    expect(paintReveals, 0);

    // 2nd click skips wind-up and triggers giant brush sweep immediately
    await tester.tap(find.text('Imaginer un dessin'));
    await tester.pumpAndSettle();
    expect(paintReveals, 1);

    // Natural wind-up completion also triggers giant brush sweep cleanly
    await tester.tap(find.text('Imaginer un dessin'));
    await tester.pump(const Duration(milliseconds: 350));
    await tester.pumpAndSettle();
    expect(paintReveals, 2);
  });
}
