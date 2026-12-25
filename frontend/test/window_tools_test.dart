import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:ratatosk_frontend/app/ratatosk_app.dart';
import 'package:ratatosk_frontend/core/auth/session_controller.dart';
import 'package:ratatosk_frontend/core/commands/command_registry.dart';
import 'package:ratatosk_frontend/core/l10n/language_picker_panel.dart';
import 'package:ratatosk_frontend/core/l10n/locale_controller.dart';
import 'package:ratatosk_frontend/core/network/ratatosk_api_client.dart';
import 'package:ratatosk_frontend/design_system/design_system.dart';
import 'package:ratatosk_frontend/features/chat/controllers/chat_controller.dart';

void main() {
  testWidgets(
    'Dynamic Tool Discovery + GitHub-backed 80-language picker + EN compiled backup + live SSE client_tool_request',
    (tester) async {
      SharedPreferences.setMockInitialValues({});
      await tester.binding.setSurfaceSize(const Size(1280, 820));
      addTearDown(() => tester.binding.setSurfaceSize(null));

      // Mock GitHub raw/API returning a catalog with 80 languages (including EN, FR, ES, JA)
      final githubMockClient = MockClient((request) async {
        final url = request.url.toString();
        if (url.endsWith('/index.json')) {
          final langs = <Map<String, dynamic>>[
            {
              'code': 'en',
              'short_code': 'EN',
              'native_name': 'English',
              'english_name': 'English',
              'file': 'en.json',
            },
            {
              'code': 'fr',
              'short_code': 'FR',
              'native_name': 'Français',
              'english_name': 'French',
              'file': 'fr.json',
            },
            {
              'code': 'es',
              'short_code': 'ES',
              'native_name': 'Español',
              'english_name': 'Spanish',
              'file': 'es.json',
            },
            {
              'code': 'ja',
              'short_code': 'JA',
              'native_name': '日本語',
              'english_name': 'Japanese',
              'file': 'ja.json',
            },
            for (var i = 0; i < 76; i++)
              {
                'code': 'l$i',
                'short_code': 'L$i',
                'native_name': 'Langue $i',
                'english_name': 'Language $i',
                'file': 'l$i.json',
              },
          ];
          return http.Response(
            jsonEncode({'version': 1, 'default_locale': 'en', 'languages': langs}),
            200,
            headers: {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (url.endsWith('/es.json')) {
          // Partial Spanish pack: missing keys MUST fall back to compiled English!
          return http.Response(
            jsonEncode({
              'sidebarNewChat': 'Nueva conversación',
              'welcomeSubtitle': '¿Qué te gustaría descubrir hoy?',
            }),
            200,
            headers: {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (url.endsWith('/ja.json')) {
          return http.Response(
            jsonEncode({'sidebarNewChat': '新しい会話'}),
            200,
            headers: {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response('[]', 404);
      });

      final themeController = ThemeController();
      final localeController = LocaleController(
        httpClient: githubMockClient,
      );
      final commandRegistry = CommandRegistry();
      final easterEggs = EasterEggRegistry();

      Map<String, dynamic>? capturedStreamBody;
      final postedToolResults = <String, Map<String, dynamic>>{};

      final mockClient = MockClient.streaming((request, bodyStream) async {
        final rawBody = await bodyStream.bytesToString();
        final path = request.url.path;

        if (path == '/auth/login') {
          return http.StreamedResponse(
            Stream.value(
              utf8.encode(
                jsonEncode({
                  'access_token': 'fake-jwt',
                  'refresh_token': 'fake-refresh',
                }),
              ),
            ),
            200,
            headers: {'content-type': 'application/json'},
          );
        }

        if (path == '/db/users/me') {
          return http.StreamedResponse(
            Stream.value(
              utf8.encode(
                jsonEncode({
                  'id': 'u1',
                  'username': 'phantom',
                  'is_admin': true,
                  'is_active': true,
                }),
              ),
            ),
            200,
            headers: {'content-type': 'application/json'},
          );
        }

        if (path == '/chat/models') {
          return http.StreamedResponse(
            Stream.value(
              utf8.encode(
                jsonEncode([
                  {
                    'id': 'gemini-4-neon',
                    'provider': 'google',
                    'display_name': 'Gemini 4 Neon',
                    'tasks': ['text-generation'],
                    'is_recommended': true,
                    'rank': 1,
                  },
                ]),
              ),
            ),
            200,
            headers: {'content-type': 'application/json'},
          );
        }

        if (path.startsWith('/chat/client-tools/') && path.endsWith('/result')) {
          final invId = path.split('/')[3];
          postedToolResults[invId] =
              jsonDecode(rawBody) as Map<String, dynamic>;
          return http.StreamedResponse(
            Stream.value(
              utf8.encode(jsonEncode({'resolved': true, 'invocation_id': invId})),
            ),
            200,
            headers: {'content-type': 'application/json'},
          );
        }

        if (path == '/chat/stream') {
          capturedStreamBody = jsonDecode(rawBody) as Map<String, dynamic>;
          final sse = StringBuffer()
            ..writeln('event: tool_call')
            ..writeln(
              'data: ${jsonEncode({'type': 'tool_call', 'id': 'tc1', 'name': 'app__ui_theme_set', 'args': {'theme_id': 'yggdrasil'}})}',
            )
            ..writeln()
            ..writeln('event: client_tool_request')
            ..writeln(
              'data: ${jsonEncode({'type': 'client_tool_request', 'invocation_id': 'ct_theme_1', 'tool_name': 'app__ui_theme_set', 'command_id': 'ui.theme.set', 'args': {'theme_id': 'yggdrasil'}})}',
            )
            ..writeln()
            ..writeln('event: client_tool_request')
            ..writeln(
              'data: ${jsonEncode({'type': 'client_tool_request', 'invocation_id': 'ct_lang_2', 'tool_name': 'app__ui_locale_set', 'command_id': 'ui.locale.set', 'args': {'locale': 'es'}})}',
            )
            ..writeln()
            ..writeln('event: text')
            ..writeln(
              'data: ${jsonEncode({'type': 'text', 'delta': 'Done!'})}',
            )
            ..writeln()
            ..writeln('event: done')
            ..writeln(
              'data: ${jsonEncode({'type': 'done', 'model': 'gemini-4-neon', 'usage': {'input_tokens': 10, 'output_tokens': 5, 'cost': 0.0, 'currency': 'USD'}})}',
            )
            ..writeln();
          return http.StreamedResponse(
            Stream.value(utf8.encode(sse.toString())),
            200,
            headers: {'content-type': 'text/event-stream'},
          );
        }

        return http.StreamedResponse(
          Stream.value(utf8.encode('[]')),
          200,
          headers: {'content-type': 'application/json'},
        );
      });

      final api = RatatoskApiClient(
        baseUrl: 'http://test.local',
        httpClient: mockClient,
      );

      final session = SessionController(apiClient: api);
      await session.login(
        serverUrl: 'http://test.local',
        username: 'phantom',
        password: 'pw',
      );
      final chat = ChatController(
        session: session,
        commandRegistry: commandRegistry,
      );

      await tester.pumpWidget(
        RatatoskApp(
          themeController: themeController,
          localeController: localeController,
          easterEggs: easterEggs,
          commandRegistry: commandRegistry,
          sessionController: session,
          chatController: chat,
        ),
      );
      await tester.pumpAndSettle();
      await chat.bootstrap();

      // 1. Default backup language is compiled English ('en')!
      expect(localeController.activeCode, 'en');
      expect(find.text('New conversation'), findsOneWidget);

      // 2. Exported client tools expose explicit `ui.locale.list` / `ui.locale.set` (no binary toggle),
      //    and never locked `yggdrasil` or kornak `workspace.split.*`
      final exportedIds = [
        for (final spec in commandRegistry.exportClientToolSpecs())
          spec['command_id'] as String,
      ];
      expect(exportedIds, contains('ui.theme.set'));
      expect(exportedIds, contains('ui.locale.list'));
      expect(exportedIds, contains('ui.locale.set'));
      expect(exportedIds, isNot(contains('ui.locale.toggle')));
      expect(exportedIds, isNot(contains('yggdrasil')));

      // 3. Live SSE `client_tool_request` switches theme to Yggdrasil AND downloads Spanish from GitHub!
      await chat.sendMessage('Switch to Yggdrasil theme and Spanish');
      await tester.runAsync(
        () => Future<void>.delayed(const Duration(milliseconds: 50)),
      );
      await tester.pumpAndSettle();

      expect(capturedStreamBody?['tool_discovery_mode'], 'dynamic');
      expect(themeController.activeThemeId, 'yggdrasil');
      expect(localeController.activeCode, 'es');
      // Translated Spanish key renders live (sidebar button + chat header)!
      expect(find.text('Nueva conversación'), findsAtLeastNWidgets(1));
      // Unspecified key falls back seamlessly to compiled English!
      expect(find.text('My conversations'), findsOneWidget);

      expect(postedToolResults['ct_theme_1']?['ok'], isTrue);
      expect(postedToolResults['ct_lang_2']?['ok'], isTrue);
      expect(postedToolResults['ct_lang_2']?['result']?['locale'], 'es');
      expect(postedToolResults['ct_lang_2']?['result']?['language_name'], 'Español');

      // 4. Open the 80-language searchable picker from the top bar, search for Japanese, and switch!
      await tester.tap(find.text('ES'));
      await tester.pumpAndSettle();
      expect(find.text('Languages (80)'), findsOneWidget);

      await tester.enterText(
        find.descendant(
          of: find.byType(LanguagePickerPanel),
          matching: find.byType(TextField),
        ),
        'Japanese',
      );
      await tester.pumpAndSettle();
      expect(find.text('日本語'), findsOneWidget);

      await tester.tap(find.text('日本語'));
      await tester.runAsync(
        () => Future<void>.delayed(const Duration(milliseconds: 30)),
      );
      await tester.pumpAndSettle();
      expect(localeController.activeCode, 'ja');
      expect(find.text('新しい会話'), findsAtLeastNWidgets(1));
    },
  );
}
