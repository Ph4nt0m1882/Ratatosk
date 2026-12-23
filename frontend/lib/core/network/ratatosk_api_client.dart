import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;

class RatatoskApiException implements Exception {
  const RatatoskApiException({
    required this.statusCode,
    required this.message,
    this.code,
  });

  final int statusCode;
  final String message;
  final String? code;

  @override
  String toString() => 'HTTP $statusCode: $message';
}

/// Parsed Server-Sent Event frame from `/chat/stream` or `/v1/*`.
class SseEventFrame {
  const SseEventFrame({this.event, required this.data});

  final String? event;
  final String data;

  Map<String, dynamic>? tryDecodeJson() {
    try {
      final decoded = jsonDecode(data);
      return decoded is Map<String, dynamic> ? decoded : null;
    } catch (_) {
      return null;
    }
  }
}

/// Accumulates high-frequency streaming deltas and notifies listeners at most once per
/// frame (~16ms / 60fps) so SSE streaming stays butter-smooth (Rule 1.2).
class FrameBatchedStringNotifier extends ValueNotifier<String> {
  FrameBatchedStringNotifier([super.initial = '']);

  final StringBuffer _buffer = StringBuffer();
  Timer? _flushTimer;

  void append(String chunk) {
    if (chunk.isEmpty) return;
    _buffer.write(chunk);
    _flushTimer ??= Timer(const Duration(milliseconds: 16), flush);
  }

  void flush() {
    _flushTimer?.cancel();
    _flushTimer = null;
    if (_buffer.isEmpty) return;
    final next = '$value$_buffer';
    _buffer.clear();
    value = next;
  }

  void reset([String next = '']) {
    _flushTimer?.cancel();
    _flushTimer = null;
    _buffer.clear();
    value = next;
  }

  @override
  void dispose() {
    _flushTimer?.cancel();
    super.dispose();
  }
}

/// Centralized HTTP + SSE client with automatic Bearer injection and 401 refresh hook.
class RatatoskApiClient {
  RatatoskApiClient({
    http.Client? httpClient,
    String baseUrl = 'http://127.0.0.1:8000',
  })  : _http = httpClient ?? http.Client(),
        _baseUrl = normalizeBaseUrl(baseUrl);

  final http.Client _http;
  String _baseUrl;
  String? _accessToken;

  /// Optional async hook invoked once on HTTP 401 to renew the session token.
  Future<String?> Function()? onTokenExpired;

  String get baseUrl => _baseUrl;
  String? get accessToken => _accessToken;

  static String normalizeBaseUrl(String raw) {
    final trimmed = raw.trim().replaceAll(RegExp(r'/+$'), '');
    if (trimmed.isEmpty) return 'http://127.0.0.1:8000';
    if (!trimmed.startsWith('http://') && !trimmed.startsWith('https://')) {
      return 'http://$trimmed';
    }
    return trimmed;
  }

  void configure({String? baseUrl, String? accessToken}) {
    if (baseUrl != null) _baseUrl = normalizeBaseUrl(baseUrl);
    if (accessToken != null) _accessToken = accessToken;
  }

  void clearToken() => _accessToken = null;

  Uri _uri(String path, [Map<String, dynamic>? query]) {
    final cleanPath = path.startsWith('/') ? path : '/$path';
    final base = Uri.parse('$_baseUrl$cleanPath');
    if (query == null || query.isEmpty) return base;
    return base.replace(
      queryParameters: {
        for (final e in query.entries)
          if (e.value != null) e.key: e.value.toString(),
      },
    );
  }

  Map<String, String> _headers({
    bool jsonBody = false,
    bool sse = false,
    Map<String, String>? extra,
  }) {
    return {
      'Accept': sse ? 'text/event-stream' : 'application/json',
      if (jsonBody) 'Content-Type': 'application/json',
      if (_accessToken != null && _accessToken!.isNotEmpty)
        'Authorization': 'Bearer $_accessToken',
      ...?extra,
    };
  }

  Future<dynamic> getJson(
    String path, {
    Map<String, dynamic>? query,
    Duration timeout = const Duration(seconds: 20),
  }) =>
      _sendJson('GET', path, query: query, timeout: timeout);

  Future<dynamic> postJson(
    String path, {
    Object? body,
    Map<String, dynamic>? query,
    Duration timeout = const Duration(seconds: 30),
  }) =>
      _sendJson('POST', path, body: body, query: query, timeout: timeout);

  Future<dynamic> patchJson(
    String path, {
    Object? body,
    Map<String, dynamic>? query,
    Duration timeout = const Duration(seconds: 20),
  }) =>
      _sendJson('PATCH', path, body: body, query: query, timeout: timeout);

  Future<dynamic> putJson(
    String path, {
    Object? body,
    Map<String, dynamic>? query,
    Duration timeout = const Duration(seconds: 20),
  }) =>
      _sendJson('PUT', path, body: body, query: query, timeout: timeout);

  Future<dynamic> deleteJson(
    String path, {
    Map<String, dynamic>? query,
    Duration timeout = const Duration(seconds: 20),
  }) =>
      _sendJson('DELETE', path, query: query, timeout: timeout);

  Future<dynamic> _sendJson(
    String method,
    String path, {
    Object? body,
    Map<String, dynamic>? query,
    required Duration timeout,
    bool retried = false,
  }) async {
    final req = http.Request(method, _uri(path, query));
    req.headers.addAll(_headers(jsonBody: body != null));
    if (body != null) {
      req.body = jsonEncode(body);
    }

    final streamed = await _http.send(req).timeout(timeout);
    final resp = await http.Response.fromStream(streamed);

    if (resp.statusCode == 401 && !retried && onTokenExpired != null) {
      final renewed = await onTokenExpired!();
      if (renewed != null && renewed.isNotEmpty) {
        _accessToken = renewed;
        return _sendJson(
          method,
          path,
          body: body,
          query: query,
          timeout: timeout,
          retried: true,
        );
      }
    }

    if (resp.statusCode >= 400) {
      throw _parseError(resp.statusCode, resp.body);
    }
    if (resp.body.trim().isEmpty) return null;
    return jsonDecode(utf8.decode(resp.bodyBytes));
  }

  /// Sends an `application/x-www-form-urlencoded` POST (used by OAuth2 `/auth/login`).
  Future<dynamic> postForm(
    String path, {
    required Map<String, String> fields,
    Map<String, dynamic>? query,
    Duration timeout = const Duration(seconds: 20),
  }) async {
    final req = http.Request('POST', _uri(path, query));
    req.headers.addAll({
      'Accept': 'application/json',
      'Content-Type': 'application/x-www-form-urlencoded',
    });
    req.bodyFields = fields;

    final streamed = await _http.send(req).timeout(timeout);
    final resp = await http.Response.fromStream(streamed);
    if (resp.statusCode >= 400) {
      throw _parseError(resp.statusCode, resp.body);
    }
    if (resp.body.trim().isEmpty) return null;
    return jsonDecode(utf8.decode(resp.bodyBytes));
  }

  /// Uploads a binary file as `multipart/form-data` (used by `/db/attachments/upload`).
  Future<dynamic> uploadMultipart(
    String path, {
    required String fieldName,
    required String filename,
    required List<int> bytes,
    Map<String, String>? fields,
    Map<String, dynamic>? query,
    Duration timeout = const Duration(seconds: 60),
    bool retried = false,
  }) async {
    final req = http.MultipartRequest('POST', _uri(path, query));
    req.headers.addAll(_headers());
    if (fields != null) req.fields.addAll(fields);
    req.files.add(
      http.MultipartFile.fromBytes(fieldName, bytes, filename: filename),
    );

    final streamed = await _http.send(req).timeout(timeout);
    final resp = await http.Response.fromStream(streamed);
    if (resp.statusCode == 401 && !retried && onTokenExpired != null) {
      final renewed = await onTokenExpired!();
      if (renewed != null && renewed.isNotEmpty) {
        _accessToken = renewed;
        return uploadMultipart(
          path,
          fieldName: fieldName,
          filename: filename,
          bytes: bytes,
          fields: fields,
          query: query,
          timeout: timeout,
          retried: true,
        );
      }
    }
    if (resp.statusCode >= 400) {
      throw _parseError(resp.statusCode, resp.body);
    }
    if (resp.body.trim().isEmpty) return null;
    return jsonDecode(utf8.decode(resp.bodyBytes));
  }

  /// Fetches raw bytes (e.g. authenticated attachment previews).
  Future<Uint8List> getBytes(
    String path, {
    Map<String, dynamic>? query,
    Duration timeout = const Duration(seconds: 20),
    bool retried = false,
  }) async {
    final req = http.Request('GET', _uri(path, query));
    req.headers.addAll(_headers());
    final streamed = await _http.send(req).timeout(timeout);
    final resp = await http.Response.fromStream(streamed);
    if (resp.statusCode == 401 && !retried && onTokenExpired != null) {
      final renewed = await onTokenExpired!();
      if (renewed != null && renewed.isNotEmpty) {
        _accessToken = renewed;
        return getBytes(path, query: query, timeout: timeout, retried: true);
      }
    }
    if (resp.statusCode >= 400) {
      throw _parseError(resp.statusCode, resp.body);
    }
    return resp.bodyBytes;
  }

  /// Streams parsed SSE frames from a POST endpoint (e.g. `/chat/stream`),
  /// supporting clean token refresh on 401 before opening the stream.
  Stream<SseEventFrame> streamSse(
    String path, {
    required Object body,
    Map<String, dynamic>? query,
    bool retried = false,
  }) async* {
    final req = http.Request('POST', _uri(path, query));
    req.headers.addAll(_headers(jsonBody: true, sse: true));
    req.body = jsonEncode(body);

    final resp = await _http.send(req);
    if (resp.statusCode == 401 && !retried && onTokenExpired != null) {
      await resp.stream.drain<void>();
      final renewed = await onTokenExpired!();
      if (renewed != null && renewed.isNotEmpty) {
        _accessToken = renewed;
        yield* streamSse(path, body: body, query: query, retried: true);
        return;
      }
    }
    if (resp.statusCode >= 400) {
      final errBody = await resp.stream.bytesToString();
      throw _parseError(resp.statusCode, errBody);
    }

    String? currentEvent;
    final dataLines = <String>[];

    await for (final line
        in resp.stream.transform(utf8.decoder).transform(const LineSplitter())) {
      if (line.isEmpty) {
        if (dataLines.isNotEmpty) {
          yield SseEventFrame(
            event: currentEvent,
            data: dataLines.join('\n'),
          );
          dataLines.clear();
          currentEvent = null;
        }
        continue;
      }
      if (line.startsWith(':')) continue;
      if (line.startsWith('event:')) {
        currentEvent = line.substring(6).trim();
      } else if (line.startsWith('data:')) {
        dataLines.add(line.substring(5).trimLeft());
      }
    }

    if (dataLines.isNotEmpty) {
      yield SseEventFrame(event: currentEvent, data: dataLines.join('\n'));
    }
  }

  RatatoskApiException _parseError(int statusCode, String rawBody) {
    try {
      final decoded = jsonDecode(rawBody);
      if (decoded is Map<String, dynamic>) {
        if (decoded['error'] is Map<String, dynamic>) {
          final err = decoded['error'] as Map<String, dynamic>;
          return RatatoskApiException(
            statusCode: statusCode,
            message: (err['message'] ?? 'Request failed').toString(),
            code: err['code']?.toString(),
          );
        }
        if (decoded['detail'] != null) {
          return RatatoskApiException(
            statusCode: statusCode,
            message: decoded['detail'].toString(),
          );
        }
      }
    } catch (_) {
      // Fallback to raw body preview below.
    }
    final clean = rawBody.trim();
    return RatatoskApiException(
      statusCode: statusCode,
      message: clean.isEmpty ? 'HTTP $statusCode' : clean.substring(0, clean.length.clamp(0, 280)),
    );
  }

  void dispose() => _http.close();
}
