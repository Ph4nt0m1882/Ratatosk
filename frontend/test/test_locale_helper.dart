import 'dart:io';

import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:ratatosk_frontend/core/l10n/locale_controller.dart';

/// Builds a [LocaleController] backed by a mocked GitHub HTTP client that serves
/// the repository's `../assets/l10n/*.json` files so tests exercise the real HTTP path.
LocaleController createTestGithubLocaleController() {
  final mock = MockClient((request) async {
    final seg = request.url.pathSegments.isNotEmpty
        ? request.url.pathSegments.last
        : '';
    final f = File('../assets/l10n/$seg');
    if (f.existsSync()) {
      return http.Response(
        f.readAsStringSync(),
        200,
        headers: const {'content-type': 'application/json; charset=utf-8'},
      );
    }
    return http.Response('[]', 404);
  });
  return LocaleController(httpClient: mock);
}
