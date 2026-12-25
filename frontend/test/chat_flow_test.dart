import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:ratatosk_frontend/app/ratatosk_app.dart';
import 'package:ratatosk_frontend/core/auth/session_controller.dart';
import 'package:ratatosk_frontend/core/network/ratatosk_api_client.dart';
import 'package:ratatosk_frontend/design_system/design_system.dart';
import 'package:ratatosk_frontend/features/chat/controllers/chat_controller.dart';
import 'package:ratatosk_frontend/widgets/animated_ratatosk.dart';

import 'test_locale_helper.dart';

/// Controllable fake HTTP client supporting both JSON REST calls and live SSE streams.
class _FakeRatatoskHttpClient extends http.BaseClient {
  StreamController<List<int>>? activeSseStream;
  final List<({String method, String path, String body})> recordedRequests = [];
  bool hookApprovedCalled = false;
  bool? lastHookApprovedValue;
  String conversationTitle = "Découverte d'Yggdrasil";
  bool conversationDeleted = false;

  void emitSse(Map<String, dynamic> event) {
    final ctrl = activeSseStream;
    if (ctrl == null || ctrl.isClosed) return;
    ctrl.add(utf8.encode('data: ${jsonEncode(event)}\n\n'));
  }

  Future<void> closeSse() async {
    final ctrl = activeSseStream;
    if (ctrl != null && !ctrl.isClosed) {
      await ctrl.close();
    }
  }

  @override
  Future<http.StreamedResponse> send(http.BaseRequest request) async {
    final path = request.url.path;
    final bodyText = request is http.Request ? request.body : '';
    recordedRequests.add((method: request.method, path: path, body: bodyText));

    http.StreamedResponse jsonResp(Object data, {int status = 200}) {
      final bytes = utf8.encode(jsonEncode(data));
      return http.StreamedResponse(
        Stream.value(bytes),
        status,
        headers: const {'content-type': 'application/json'},
      );
    }

    if (path == '/health/ready') {
      return jsonResp({'status': 'ready'});
    }
    if (path == '/auth/login') {
      return jsonResp({
        'access_token': 'tok_live_123',
        'refresh_token': 'ref_live_456',
      });
    }
    if (path == '/db/users/me') {
      return jsonResp({
        'id': 'u_1',
        'username': 'aymeric',
        'is_admin': true,
        'is_active': true,
      });
    }
    if (path == '/chat/models') {
      return jsonResp([
        {
          'id': 'gemini-2.5-flash',
          'provider': 'google',
          'display_name': 'Gemini 2.5 Flash',
          'category': 'text',
          'is_recommended': true,
          'rank': 1,
        },
      ]);
    }
    if (path == '/db/conversations/list') {
      if (conversationDeleted) return jsonResp([]);
      return jsonResp([
        {
          'id': 'conv_42',
          'title': conversationTitle,
          'updated_at': '2026-12-23T18:00:00Z',
        },
      ]);
    }
    if (path == '/db/conversations/manager') {
      return jsonResp({
        'id': 'conv_42',
        'title': conversationTitle,
        'total_cost': 0.0042,
        'currency': 'USD',
      });
    }
    if (path == '/db/conversations/messages') {
      return jsonResp([
        {'id': 'm1', 'role': 'user', 'content': 'Qui est Ratatosk ?'},
        {
          'id': 'm2',
          'role': 'assistant',
          'content': "C'est le messager d'Yggdrasil.",
          'model': 'gemini-2.5-flash',
        },
      ]);
    }
    if (path == '/db/conversations' && request.method == 'PATCH') {
      final decoded = jsonDecode(bodyText) as Map<String, dynamic>;
      conversationTitle = (decoded['title'] ?? conversationTitle).toString();
      return jsonResp({'ok': true});
    }
    if (path == '/db/conversations' && request.method == 'DELETE') {
      conversationDeleted = true;
      return jsonResp({'ok': true});
    }
    if (path == '/db/commands/list') {
      return jsonResp([
        {'name': 'resume', 'description': 'Résumer le texte'},
      ]);
    }
    if (path == '/db/rules/list') {
      return jsonResp([
        {'name': 'concis', 'description': 'Réponses courtes'},
      ]);
    }
    if (path == '/db/hooks/confirm/hk_99') {
      hookApprovedCalled = true;
      final decoded = jsonDecode(bodyText) as Map<String, dynamic>;
      lastHookApprovedValue = decoded['approved'] as bool?;
      return jsonResp({'ok': true});
    }
    if (path == '/chat/stream') {
      activeSseStream = StreamController<List<int>>();
      return http.StreamedResponse(
        activeSseStream!.stream,
        200,
        headers: const {'content-type': 'text/event-stream'},
      );
    }

    return jsonResp({'detail': 'Not found: $path'}, status: 404);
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
  });

  testWidgets(
    'End-to-end Chat flow: inline sign-in, /command autocomplete, SSE thinking, hook approval, markdown code & cost footer',
    (tester) async {
      tester.view.physicalSize = const Size(1280, 860);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.resetPhysicalSize);

      final fakeHttp = _FakeRatatoskHttpClient();
      final apiClient = RatatoskApiClient(httpClient: fakeHttp);
      final session = SessionController(apiClient: apiClient);
      final chat = ChatController(session: session);
      final themeCtrl = ThemeController();
      final localeCtrl = createTestGithubLocaleController();
      final eggs = EasterEggRegistry(eggs: const []);

      addTearDown(() async {
        await fakeHttp.closeSse();
        chat.dispose();
        session.dispose();
        themeCtrl.dispose();
        localeCtrl.dispose();
        eggs.dispose();
      });

      await localeCtrl.setLocaleByCode('fr');
      await tester.pumpWidget(
        RatatoskApp(
          themeController: themeCtrl,
          localeController: localeCtrl,
          easterEggs: eggs,
          sessionController: session,
          chatController: chat,
        ),
      );
      await tester.pumpAndSettle();

      // 1. Unauthenticated sidebar invites calm connection inside Settings -> Account
      expect(find.text('Non connecté'), findsOneWidget);
      await tester.tap(find.text('Non connecté'));
      await tester.pumpAndSettle();
      expect(find.text('Connexion au serveur Ratatosk'), findsOneWidget);

      // Fill password and submit sign-in inline
      final passField = find.widgetWithText(TextField, '').last;
      await tester.enterText(passField, 'secret123');
      await tester.tap(find.text('Se connecter'));
      await tester.pumpAndSettle();

      // Settings Account card now reflects authenticated session; return to Chat
      expect(session.isAuthenticated, isTrue);
      expect(find.text('Se déconnecter'), findsOneWidget);
      await tester.tap(find.text("Retour à l'accueil").first);
      await tester.pumpAndSettle();

      // Sidebar & Chat composer immediately reflect authenticated user & live data
      expect(find.text('aymeric'), findsOneWidget);
      expect(find.text('Gardien (Admin)'), findsOneWidget);
      expect(find.text("Découverte d'Yggdrasil"), findsOneWidget);
      expect(find.text('Gemini 2.5 Flash'), findsOneWidget);

      // 2. Typing '/' triggers live /command autocomplete tray
      final composerField = find.byType(TextField).last;
      await tester.enterText(composerField, '/res');
      await tester.pumpAndSettle();
      expect(find.text('/resume'), findsOneWidget);

      // 3. Send a real prompt -> transitions seamlessly from Welcome Hub to live thread
      await tester.enterText(composerField, 'Montre un exemple Python');
      await tester.pump();
      await tester.tap(find.byTooltip('Envoyer le message'));
      await tester.pump(const Duration(milliseconds: 50));

      expect(find.text('Montre un exemple Python'), findsOneWidget);
      expect(fakeHttp.activeSseStream, isNotNull);

      // 4. Emit live Thinking + Tool Call + Inline Hook Confirmation SSE events
      fakeHttp.emitSse({'type': 'thinking', 'delta': 'Je prépare le script...'});
      fakeHttp.emitSse({
        'type': 'tool_call',
        'id': 'tc_1',
        'name': 'web_search',
        'args': {'q': 'ratatosk'},
      });
      fakeHttp.emitSse({
        'type': 'tool_confirmation',
        'confirmation_id': 'hk_99',
        'tool_name': 'shell_exec',
        'hook_name': 'Garde-fou Terminal',
        'message': "Autoriser l'exécution de ls ?",
        'args': {'cmd': 'ls'},
      });

      // Let FrameBatchedStringNotifier flush (16ms) + reveal animations run
      await tester.pump(const Duration(milliseconds: 40));
      await tester.pump(const Duration(milliseconds: 280));

      expect(find.text('Réflexion en cours'), findsOneWidget);
      expect(find.text('Je prépare le script...'), findsOneWidget);
      expect(find.text('web_search'), findsOneWidget);
      expect(find.text('Garde-fou Terminal · shell_exec'), findsOneWidget);
      expect(find.text('Autoriser'), findsOneWidget);

      // 5. Approve Hook inline -> hits /db/hooks/confirm/hk_99 without leaving the thread
      await tester.tap(find.text('Autoriser'));
      await tester.pump(const Duration(milliseconds: 120));
      expect(fakeHttp.hookApprovedCalled, isTrue);
      expect(fakeHttp.lastHookApprovedValue, isTrue);
      expect(find.text('Autorisé'), findsOneWidget);

      // 6. Complete tool + stream Markdown answer with code block + sources + done
      fakeHttp.emitSse({
        'type': 'tool_result',
        'id': 'tc_1',
        'name': 'web_search',
        'result': {'ok': true},
      });
      fakeHttp.emitSse({
        'type': 'text',
        'delta': "Voici un exemple :\n\n```python\nprint('Yggdrasil')\n```\n",
      });
      fakeHttp.emitSse({
        'type': 'sources',
        'items': [
          {
            'title': 'Mythologie nordique',
            'url': 'https://example.org/yggdrasil',
          },
        ],
      });
      fakeHttp.emitSse({
        'type': 'done',
        'conversation_id': 'conv_42',
        'user_message_id': 'm_u1',
        'assistant_message_id': 'm_a1',
        'model': 'gemini-2.5-flash',
        'usage': {
          'input_tokens': 120,
          'output_tokens': 45,
          'cost': 0.0012,
          'currency': 'USD',
        },
      });
      await fakeHttp.closeSse();

      await tester.pump(const Duration(milliseconds: 50));
      await tester.pumpAndSettle();

      // Verify Markdown code island, sources chip, and tabular cost footer rendered cleanly
      expect(find.text("print('Yggdrasil')"), findsOneWidget);
      expect(find.text('python'), findsOneWidget);
      expect(find.text('Mythologie nordique'), findsOneWidget);
      expect(find.textContaining('120'), findsWidgets);
      expect(find.textContaining('0.0012'), findsWidgets);
    },
  );

  testWidgets(
    'Sidebar conversation reload, @rule autocomplete, options tray, and streaming Stop morph',
    (tester) async {
      tester.view.physicalSize = const Size(1280, 860);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.resetPhysicalSize);

      final fakeHttp = _FakeRatatoskHttpClient();
      final apiClient = RatatoskApiClient(httpClient: fakeHttp);
      final session = SessionController(apiClient: apiClient);
      final chat = ChatController(session: session);
      final themeCtrl = ThemeController();
      final localeCtrl = createTestGithubLocaleController();
      final eggs = EasterEggRegistry(eggs: const []);

      addTearDown(() async {
        await fakeHttp.closeSse();
        chat.dispose();
        session.dispose();
        themeCtrl.dispose();
        localeCtrl.dispose();
        eggs.dispose();
      });

      await session.login(
        serverUrl: 'http://127.0.0.1:8000',
        username: 'aymeric',
        password: 'pw',
      );

      await localeCtrl.setLocaleByCode('fr');
      await tester.pumpWidget(
        RatatoskApp(
          themeController: themeCtrl,
          localeController: localeCtrl,
          easterEggs: eggs,
          sessionController: session,
          chatController: chat,
        ),
      );
      await tester.pumpAndSettle();

      // Open existing conversation from sidebar -> loads persisted messages + cost badge
      await tester.tap(find.text("Découverte d'Yggdrasil"));
      await tester.pumpAndSettle();
      expect(find.text('Qui est Ratatosk ?'), findsOneWidget);
      expect(find.text("C'est le messager d'Yggdrasil."), findsOneWidget);
      expect(find.textContaining('0.0042'), findsOneWidget);

      // Expand composer Options tray (search / history / builtin tools / temperature)
      await tester.tap(find.text('Options'));
      await tester.pumpAndSettle();
      expect(find.text('Web complet'), findsOneWidget);
      expect(find.text('Outils intégrés'), findsOneWidget);

      // Type '@' -> triggers live @rule autocomplete chip
      final composerField = find.byType(TextField).last;
      await tester.enterText(composerField, '@con');
      await tester.pumpAndSettle();
      expect(find.text('@concis'), findsOneWidget);

      // Send while streaming stays open -> Stop button cancels stream cleanly
      await tester.enterText(composerField, 'Flux interrompu');
      await tester.pump();
      await tester.tap(find.byTooltip('Envoyer le message'));
      await tester.pump(const Duration(milliseconds: 50));
      expect(chat.isStreaming, isTrue);

      await tester.tap(find.byTooltip('Arrêter la réponse'));
      await tester.pumpAndSettle();
      expect(chat.isStreaming, isFalse);
    },
  );
}
