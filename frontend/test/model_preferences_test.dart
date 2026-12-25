import 'dart:convert';
import 'dart:io';

import 'package:flutter/gestures.dart';
import 'package:flutter_svg/flutter_svg.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:ratatosk_frontend/app/ratatosk_app.dart';
import 'package:ratatosk_frontend/core/auth/session_controller.dart';
import 'package:ratatosk_frontend/core/network/ratatosk_api_client.dart';
import 'package:ratatosk_frontend/design_system/design_system.dart';
import 'package:ratatosk_frontend/features/chat/controllers/chat_controller.dart';
import 'package:ratatosk_frontend/features/chat/controllers/model_preferences_controller.dart';
import 'package:ratatosk_frontend/features/chat/models/chat_models.dart';
import 'package:ratatosk_frontend/features/chat/models/model_preferences.dart';

import 'test_locale_helper.dart';
import 'package:ratatosk_frontend/features/chat/widgets/provider_logo_badge.dart';
import 'package:ratatosk_frontend/widgets/animated_ratatosk.dart';

class _MockCatalogAndPrefsHttp extends http.BaseClient {
  String? syncedYaml;
  int putPrefCount = 0;
  int logoFetchCount = 0;

  @override
  Future<http.StreamedResponse> send(http.BaseRequest request) async {
    final path = request.url.path;
    final bodyText = request is http.Request ? request.body : '';

    http.StreamedResponse jsonResp(Object data, {int status = 200}) {
      return http.StreamedResponse(
        Stream.value(utf8.encode(jsonEncode(data))),
        status,
        headers: const {'content-type': 'application/json'},
      );
    }

    if (path == '/health/ready') return jsonResp({'status': 'ready'});
    if (path == '/auth/login') {
      return jsonResp({'access_token': 'tok', 'refresh_token': 'ref'});
    }
    if (path == '/db/users/me') {
      return jsonResp({'id': 'u1', 'username': 'aymeric', 'is_admin': true});
    }
    if (path == '/db/conversations/list' ||
        path == '/db/commands/list' ||
        path == '/db/rules/list') {
      return jsonResp([]);
    }
    if (path == '/chat/models') {
      return jsonResp([
        {
          'id': 'gemini-4-neon',
          'provider': 'google',
          'provider_display_name': 'Google',
          'provider_logo_slug': 'google',
          'display_name': 'Gemini 4 Neon',
          'tasks': ['text-generation'],
          'lifecycle_status': 'active',
          'input_price_per_1m': 3.0,
          'output_price_per_1m': 15.0,
          'is_recommended': true,
          'rank': 1,
        },
        {
          'id': 'gemini-2.0-flash',
          'provider': 'google',
          'provider_display_name': 'Google',
          'provider_logo_slug': 'google',
          'display_name': 'Gemini 2.0 Flash',
          'tasks': ['text-generation'],
          'tier': 'legacy',
          'lifecycle_status': 'deprecated',
          'deprecation_note': 'Legacy generation — slated for retirement',
          'input_price_per_1m': 0.1,
          'output_price_per_1m': 0.4,
          'rank': 20,
        },
        {
          'id': 'openai/gpt-4.1-mini',
          'provider': 'openai',
          'provider_display_name': 'OpenAI',
          'provider_logo_slug': 'openai',
          'display_name': 'GPT-4.1 Mini',
          'tasks': ['text-generation'],
          'lifecycle_status': 'active',
          'input_price_per_1m': 0.4,
          'output_price_per_1m': 1.6,
          'rank': 100,
        },
        {
          'id': 'gemini-nano-banana-3',
          'provider': 'google',
          'provider_display_name': 'Gemini',
          'provider_logo_slug': 'google',
          'display_name': 'Nano Banana 3',
          'tasks': ['text-to-image'],
          'lifecycle_status': 'active',
          'rank': 25,
        },
      ]);
    }
    if (path.startsWith('/chat/providers/') && path.endsWith('/logo')) {
      logoFetchCount++;
      // Real lobe-icons style SVG with `1em` dimensions & trailing `<defs>` to verify normalization!
      const svg =
          '<svg height="1em" style="flex:none;line-height:1" viewBox="0 0 24 24" width="1em" xmlns="http://www.w3.org/2000/svg">'
          '<path d="M12 2L22 12L12 22L2 12Z" fill="url(#g1)"/>'
          '<defs><linearGradient id="g1"><stop stop-color="#4285F4"/></linearGradient></defs></svg>';
      return http.StreamedResponse(
        Stream.value(utf8.encode(svg)),
        200,
        headers: const {'content-type': 'image/svg+xml'},
      );
    }
    if (path == '/db/preferences/model.yaml') {
      if (request.method == 'GET') {
        if (syncedYaml == null) return jsonResp({'detail': 'Not found'}, status: 404);
        return jsonResp({
          'key': 'model.yaml',
          'format': 'yaml',
          'content': syncedYaml,
          'content_hash': 'abc',
          'created_at': '2026-12-23T18:00:00Z',
          'updated_at': '2026-12-23T18:00:00Z',
        });
      }
      if (request.method == 'PUT') {
        putPrefCount++;
        final body = jsonDecode(bodyText) as Map<String, dynamic>;
        syncedYaml = body['content'] as String?;
        return jsonResp({
          'key': 'model.yaml',
          'format': 'yaml',
          'content': syncedYaml,
          'content_hash': 'def',
          'created_at': '2026-12-23T18:00:00Z',
          'updated_at': '2026-12-23T18:00:00Z',
        });
      }
    }
    return jsonResp({'detail': 'Not found'}, status: 404);
  }
}

void main() {
  setUpAll(() {
    final rawSvg = File('assets/brandings/ratatosk.svg').readAsStringSync();
    RatatoskMesh.cacheSvgString('assets/brandings/ratatosk.svg', rawSvg);
    const idlePath = 'assets/icones/universes/gamepad_idle.avsvg.json';
    DsVectorAnimData.cacheJsonString(idlePath, File(idlePath).readAsStringSync());
  });

  setUp(() {
    SharedPreferences.setMockInitialValues({});
    ProviderLogoBadge.clearCache();
  });

  test('model.yaml parser & serializer strictly preserve order and availability states', () {
    const raw = '''
# User preferences
version: 1
tasks:
  text:
    - openai/gpt-4.1-mini
    - gemini-2.0-flash
    - removed-model-1999
  image:
    - "nano banana 3"
''';
    final parsed = parseModelPreferencesYaml(raw);
    expect(parsed.modelsForTask('text-generation'), [
      'openai/gpt-4.1-mini',
      'gemini-2.0-flash',
      'removed-model-1999',
    ]);
    expect(parsed.modelsForTask('text-to-image'), ['nano banana 3']);

    // Roundtrip keeps exact order
    final roundtrip = parseModelPreferencesYaml(
      serializeModelPreferencesYaml(parsed),
    );
    expect(
      roundtrip.modelsForTask('text-generation'),
      parsed.modelsForTask('text-generation'),
    );

    // Resolution marks active / deprecated (warning) / removed (forbidden) without deleting!
    const live = [
      ChatModelOption(
        id: 'openai/gpt-4.1-mini',
        provider: 'openai',
        displayName: 'GPT-4.1 Mini',
      ),
      ChatModelOption(
        id: 'gemini-2.0-flash',
        provider: 'google',
        displayName: 'Gemini 2.0 Flash',
        lifecycleStatus: 'deprecated',
      ),
    ];
    final resolved = parsed.resolveForTask('text-generation', live);
    expect(resolved.length, 3);
    expect(resolved[0].state, ModelAvailabilityState.active);
    expect(resolved[1].state, ModelAvailabilityState.deprecated);
    expect(resolved[2].state, ModelAvailabilityState.removed);
    expect(resolved[2].isSelectable, isFalse);
  });

  testWidgets(
    '2-tier Chat model picker shows ordered model.yaml favorites (active/warning/removed) + collapsible provider accordions with SVG logos + Settings sync',
    (tester) async {
      tester.view.physicalSize = const Size(1280, 860);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.resetPhysicalSize);

      final fakeHttp = _MockCatalogAndPrefsHttp();
      final api = RatatoskApiClient(httpClient: fakeHttp);
      final session = SessionController(apiClient: api);
      final prefsCtrl = ModelPreferencesController(
        session: session,
        persistToDisk: false,
      );
      final chat = ChatController(session: session, modelPreferences: prefsCtrl);
      final themeCtrl = ThemeController();
      final localeCtrl = createTestGithubLocaleController();
      final eggs = EasterEggRegistry(eggs: const []);

      addTearDown(() {
        chat.dispose();
        prefsCtrl.dispose();
        session.dispose();
        themeCtrl.dispose();
        localeCtrl.dispose();
        eggs.dispose();
      });

      await prefsCtrl.load();
      await prefsCtrl.addModel('text-generation', 'openai/gpt-4.1-mini');
      await prefsCtrl.addModel('text-generation', 'gemini-2.0-flash');
      await prefsCtrl.addModel('text-generation', 'retired-phantom-v1');
      // Sync is OFF by default -> zero PUT calls so far
      expect(fakeHttp.putPrefCount, 0);

      await session.login(
        serverUrl: 'http://127.0.0.1:8000',
        username: 'aymeric',
        password: 'pw',
      );
      await chat.bootstrap();

      // #1 active preferred model from model.yaml is automatically selected as default!
      expect(chat.selectedModel?.id, 'openai/gpt-4.1-mini');

      await localeCtrl.setLocaleByCode('fr');
      await tester.pumpWidget(
        RatatoskApp(
          themeController: themeCtrl,
          localeController: localeCtrl,
          easterEggs: eggs,
          sessionController: session,
          modelPreferencesController: prefsCtrl,
          chatController: chat,
        ),
      );
      await tester.pumpAndSettle();

      // Open the Chat model picker
      await tester.tap(find.text('GPT-4.1 Mini'));
      await tester.pumpAndSettle();

      // Top section shows preferred models with active, warning (⚠️) & removed (⛔) icons
      expect(find.text('Modèles préférés (model.yaml)'), findsOneWidget);
      expect(find.text('Gemini 2.0 Flash'), findsOneWidget);
      expect(find.text('retired-phantom-v1'), findsOneWidget);
      expect(find.byIcon(Icons.warning_amber_rounded), findsOneWidget);
      expect(find.byIcon(Icons.block_rounded), findsOneWidget);

      // Provider section underneath shows Google & OpenAI rows with chevrons & rendered SVGs
      expect(find.text('Par provider'), findsOneWidget);
      expect(find.text('Google'), findsOneWidget);
      expect(find.text('OpenAI'), findsOneWidget);
      expect(find.byIcon(Icons.chevron_right_rounded), findsNWidgets(2));
      expect(fakeHttp.logoFetchCount, greaterThan(0));
      expect(find.byType(SvgPicture), findsWidgets);

      // Clicking Google navigates to the dedicated full Provider page — move pointer mid-transition
      // to ensure zero RenderFractionalTranslation / !debugNeedsLayout hit-test crashes!
      final mouse = await tester.createGesture(kind: PointerDeviceKind.mouse);
      await mouse.addPointer(location: const Offset(640, 620));
      addTearDown(mouse.removePointer);

      await tester.tap(find.text('Google'));
      await tester.pump(const Duration(milliseconds: 16));
      await mouse.moveTo(const Offset(660, 640));
      await tester.pump(const Duration(milliseconds: 40));
      await mouse.moveTo(const Offset(620, 600));
      await mouse.moveTo(const Offset(10, 10));
      await tester.pumpAndSettle();
      expect(find.byIcon(Icons.arrow_back_rounded), findsOneWidget);
      expect(find.text('Modèles préférés (model.yaml)'), findsNothing);
      expect(find.text('Gemini 4 Neon'), findsOneWidget);

      // Selecting Gemini 4 Neon chooses it and closes the picker
      await tester.tap(find.text('Gemini 4 Neon'));
      await tester.pumpAndSettle();
      expect(chat.selectedModel?.id, 'gemini-4-neon');
      expect(chat.selectedModel?.modelLogoSlug, 'gemini');

      // Re-open picker and jump to Settings -> Modèles & model.yaml
      await tester.tap(find.text('Gemini 4 Neon'));
      await tester.pumpAndSettle();
      await tester.tap(find.byTooltip('Configurer model.yaml dans les réglages'));
      await tester.pumpAndSettle();

      expect(find.text('Modèles préférés & model.yaml'), findsOneWidget);
      expect(
        find.text('Synchroniser model.yaml sur la base de données'),
        findsOneWidget,
      );

      // Enabling DB sync immediately pushes local model.yaml to /db/preferences/model.yaml
      await tester.tap(
        find.text('Synchroniser model.yaml sur la base de données'),
      );
      await tester.pumpAndSettle();
      expect(prefsCtrl.syncToDb, isTrue);
      expect(fakeHttp.putPrefCount, 1);
      expect(fakeHttp.syncedYaml, contains('retired-phantom-v1'));

      // Reordering #2 (gemini-2.0-flash) up to #1 preserves new order & syncs to DB
      final upButtons = find.byIcon(Icons.keyboard_arrow_up_rounded);
      await tester.tap(upButtons.at(1));
      await tester.pumpAndSettle();
      expect(prefsCtrl.modelsForTask('text-generation').first, 'gemini-2.0-flash');
      expect(fakeHttp.putPrefCount, 2);
    },
  );
}
