import 'dart:convert';
import 'dart:io' show Platform;

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;

class LocationSuggestion {
  const LocationSuggestion({
    required this.latitude,
    required this.longitude,
    this.street = '',
    this.postalCode = '',
    this.city = '',
    this.region = '',
    this.country = '',
  });

  final double latitude;
  final double longitude;
  final String street;
  final String postalCode;
  final String city;
  final String region;
  final String country;

  String get shortLabel {
    final s = street.trim();
    final c = city.trim();
    if (s.isNotEmpty && c.isNotEmpty) return '$s, $c';
    if (c.isNotEmpty) return c;
    if (s.isNotEmpty) return s;
    return '${latitude.toStringAsFixed(4)}, ${longitude.toStringAsFixed(4)}';
  }

  String get subtitle {
    final parts = [
      if (postalCode.trim().isNotEmpty) postalCode.trim(),
      if (region.trim().isNotEmpty) region.trim(),
      if (country.trim().isNotEmpty) country.trim(),
    ];
    return parts.join(' • ');
  }
}

class InstantContextConfig {
  const InstantContextConfig({
    this.shareDateTime = true,
    this.shareLocale = true,
    this.shareDevice = false,
    this.shareLocation = false,
    this.shareWeather = false,
    this.shareClipboard = false,
    this.street = '',
    this.postalCode = '',
    this.city = '',
    this.region = '',
    this.country = '',
    this.latitude,
    this.longitude,
    this.accuracyMeters,
  });

  final bool shareDateTime;
  final bool shareLocale;
  final bool shareDevice;
  final bool shareLocation;
  final bool shareWeather;
  final bool shareClipboard;
  final String street;
  final String postalCode;
  final String city;
  final String region;
  final String country;
  final double? latitude;
  final double? longitude;
  final double? accuracyMeters;

  int get activeCount =>
      (shareDateTime ? 1 : 0) +
      (shareLocale ? 1 : 0) +
      (shareDevice ? 1 : 0) +
      (shareLocation ? 1 : 0) +
      (shareWeather ? 1 : 0) +
      (shareClipboard ? 1 : 0);

  /// Compact human label shown in UI pills ("Rue ..., Ville" or "Ville").
  String get displayLabel {
    final s = street.trim();
    final c = city.trim();
    if (s.isNotEmpty && c.isNotEmpty) return '$s, $c';
    if (c.isNotEmpty) return c;
    if (s.isNotEmpty) return s;
    return '';
  }

  InstantContextConfig copyWith({
    bool? shareDateTime,
    bool? shareLocale,
    bool? shareDevice,
    bool? shareLocation,
    bool? shareWeather,
    bool? shareClipboard,
    String? street,
    String? postalCode,
    String? city,
    String? region,
    String? country,
    double? latitude,
    double? longitude,
    double? accuracyMeters,
    bool clearCoordinates = false,
  }) {
    return InstantContextConfig(
      shareDateTime: shareDateTime ?? this.shareDateTime,
      shareLocale: shareLocale ?? this.shareLocale,
      shareDevice: shareDevice ?? this.shareDevice,
      shareLocation: shareLocation ?? this.shareLocation,
      shareWeather: shareWeather ?? this.shareWeather,
      shareClipboard: shareClipboard ?? this.shareClipboard,
      street: street ?? this.street,
      postalCode: postalCode ?? this.postalCode,
      city: city ?? this.city,
      region: region ?? this.region,
      country: country ?? this.country,
      latitude: clearCoordinates ? null : (latitude ?? this.latitude),
      longitude: clearCoordinates ? null : (longitude ?? this.longitude),
      accuracyMeters:
          clearCoordinates ? null : (accuracyMeters ?? this.accuracyMeters),
    );
  }

  Map<String, dynamic> toPrefsJson() => {
        'share_datetime': shareDateTime,
        'share_locale': shareLocale,
        'share_device': shareDevice,
        'share_location': shareLocation,
        'share_weather': shareWeather,
        'share_clipboard': shareClipboard,
        'street': street,
        'postal_code': postalCode,
        'city': city,
        'region': region,
        'country': country,
        'latitude': latitude,
        'longitude': longitude,
        'accuracy_meters': accuracyMeters,
      };

  factory InstantContextConfig.fromPrefsJson(Map<String, dynamic> json) {
    return InstantContextConfig(
      shareDateTime: (json['share_datetime'] as bool?) ?? true,
      shareLocale: (json['share_locale'] as bool?) ?? true,
      shareDevice: (json['share_device'] as bool?) ?? false,
      shareLocation: (json['share_location'] as bool?) ?? false,
      shareWeather: (json['share_weather'] as bool?) ?? false,
      shareClipboard: (json['share_clipboard'] as bool?) ?? false,
      street: (json['street'] as String?) ?? '',
      postalCode: (json['postal_code'] as String?) ?? '',
      city: (json['city'] as String?) ?? '',
      region: (json['region'] as String?) ?? '',
      country: (json['country'] as String?) ?? '',
      latitude: (json['latitude'] as num?)?.toDouble(),
      longitude: (json['longitude'] as num?)?.toDouble(),
      accuracyMeters: (json['accuracy_meters'] as num?)?.toDouble(),
    );
  }

  static String currentOsLabel() {
    if (kIsWeb) return 'Web';
    if (Platform.isLinux) return 'Linux';
    if (Platform.isWindows) return 'Windows';
    if (Platform.isMacOS) return 'macOS';
    if (Platform.isAndroid) return 'Android';
    if (Platform.isIOS) return 'iOS';
    return Platform.operatingSystem;
  }

  static String currentFormFactor() {
    if (kIsWeb) return 'web';
    if (Platform.isAndroid || Platform.isIOS) return 'mobile';
    return 'desktop';
  }

  static String _formatIsoWithOffset(DateTime dt) {
    final local = dt.toLocal();
    final offset = local.timeZoneOffset;
    final sign = offset.isNegative ? '-' : '+';
    final absMin = offset.inMinutes.abs();
    final hh = (absMin ~/ 60).toString().padLeft(2, '0');
    final mm = (absMin % 60).toString().padLeft(2, '0');
    final y = local.year.toString().padLeft(4, '0');
    final m = local.month.toString().padLeft(2, '0');
    final d = local.day.toString().padLeft(2, '0');
    final h = local.hour.toString().padLeft(2, '0');
    final min = local.minute.toString().padLeft(2, '0');
    return '$y-$m-${d}T$h:$min:00$sign$hh:$mm';
  }

  static Future<List<LocationSuggestion>> forwardGeocodeQuery(
    String rawQuery, {
    int limit = 4,
  }) async {
    final q = rawQuery.trim();
    if (q.length < 2) return const [];

    // 1. Photon (OpenStreetMap street/address search, fast & structured)
    try {
      final uri = Uri.https('photon.komoot.io', '/api/', {
        'q': q,
        'limit': '$limit',
      });
      final resp = await http.get(
        uri,
        headers: {'User-Agent': 'RatatoskApp/0.1'},
      ).timeout(const Duration(seconds: 3));

      if (resp.statusCode == 200) {
        final decoded = jsonDecode(resp.body) as Map<String, dynamic>;
        final features = decoded['features'] as List<dynamic>? ?? const [];
        final results = <LocationSuggestion>[];
        for (final f in features) {
          if (f is! Map<String, dynamic>) continue;
          final geom = f['geometry'] as Map<String, dynamic>?;
          final coords = geom?['coordinates'] as List<dynamic>?;
          final props = f['properties'] as Map<String, dynamic>? ?? const {};
          if (coords == null || coords.length < 2) continue;
          final lon = (coords[0] as num).toDouble();
          final lat = (coords[1] as num).toDouble();

          final houseNumber = (props['housenumber'] as String?)?.trim() ?? '';
          final road = (props['street'] as String?)?.trim() ?? '';
          final name = (props['name'] as String?)?.trim() ?? '';
          final osmType = (props['type'] as String?)?.trim() ?? '';
          String streetStr = [
            if (houseNumber.isNotEmpty) houseNumber,
            if (road.isNotEmpty) road,
          ].join(' ');
          if (streetStr.isEmpty &&
              name.isNotEmpty &&
              osmType != 'city' &&
              osmType != 'town' &&
              osmType != 'village') {
            streetStr = name;
          }
          final cityStr = ((props['city'] ??
                      props['town'] ??
                      props['village'] ??
                      props['locality'] ??
                      (streetStr.isEmpty ? name : '')) as String?)
                  ?.trim() ??
              '';

          results.add(
            LocationSuggestion(
              latitude: lat,
              longitude: lon,
              street: streetStr,
              postalCode: (props['postcode'] as String?)?.trim() ?? '',
              city: cityStr,
              region: (props['state'] as String?)?.trim() ?? '',
              country: (props['country'] as String?)?.trim() ?? '',
            ),
          );
        }
        if (results.isNotEmpty) return results;
      }
    } catch (_) {}

    // 2. Nominatim OpenStreetMap fallback
    try {
      final uri = Uri.https('nominatim.openstreetmap.org', '/search', {
        'q': q,
        'format': 'jsonv2',
        'addressdetails': '1',
        'limit': '$limit',
      });
      final resp = await http.get(
        uri,
        headers: {'User-Agent': 'RatatoskApp/0.1'},
      ).timeout(const Duration(seconds: 3));

      if (resp.statusCode == 200) {
        final list = jsonDecode(resp.body) as List<dynamic>;
        return list.whereType<Map<String, dynamic>>().map((item) {
          final addr = item['address'] as Map<String, dynamic>? ?? const {};
          final house = (addr['house_number'] as String?)?.trim() ?? '';
          final road =
              ((addr['road'] ?? addr['pedestrian']) as String?)?.trim() ?? '';
          final streetStr = [
            if (house.isNotEmpty) house,
            if (road.isNotEmpty) road,
          ].join(' ');
          final cityStr = ((addr['city'] ??
                      addr['town'] ??
                      addr['village'] ??
                      addr['municipality']) as String?)
                  ?.trim() ??
              '';
          return LocationSuggestion(
            latitude: double.tryParse('${item['lat']}') ?? 0.0,
            longitude: double.tryParse('${item['lon']}') ?? 0.0,
            street: streetStr,
            postalCode: (addr['postcode'] as String?)?.trim() ?? '',
            city: cityStr,
            region: (addr['state'] as String?)?.trim() ?? '',
            country: (addr['country'] as String?)?.trim() ?? '',
          );
        }).toList();
      }
    } catch (_) {}

    return const [];
  }

  static Future<LocationSuggestion?> reverseGeocodeCoordinates(
    double lat,
    double lon,
  ) async {
    try {
      final uri = Uri.https('nominatim.openstreetmap.org', '/reverse', {
        'lat': lat.toStringAsFixed(6),
        'lon': lon.toStringAsFixed(6),
        'zoom': '18',
        'format': 'jsonv2',
        'addressdetails': '1',
      });
      final resp = await http.get(
        uri,
        headers: {'User-Agent': 'RatatoskApp/0.1'},
      ).timeout(const Duration(seconds: 4));

      if (resp.statusCode == 200) {
        final item = jsonDecode(resp.body) as Map<String, dynamic>;
        final addr = item['address'] as Map<String, dynamic>? ?? const {};
        final house = (addr['house_number'] as String?)?.trim() ?? '';
        final road = ((addr['road'] ??
                    addr['pedestrian'] ??
                    addr['Residential']) as String?)
                ?.trim() ??
            '';
        final streetStr = [
          if (house.isNotEmpty) house,
          if (road.isNotEmpty) road,
        ].join(' ');
        final cityStr = ((addr['city'] ??
                    addr['town'] ??
                    addr['village'] ??
                    addr['municipality'] ??
                    addr['suburb']) as String?)
                ?.trim() ??
            '';
        return LocationSuggestion(
          latitude: lat,
          longitude: lon,
          street: streetStr,
          postalCode: (addr['postcode'] as String?)?.trim() ?? '',
          city: cityStr,
          region: (addr['state'] as String?)?.trim() ?? '',
          country: (addr['country'] as String?)?.trim() ?? '',
        );
      }
    } catch (_) {}
    return null;
  }

  Future<Map<String, dynamic>?> buildBackendPayload({
    required String uiLocale,
  }) async {
    final payload = <String, dynamic>{};

    if (shareDateTime) {
      final now = DateTime.now();
      payload['local_datetime'] = _formatIsoWithOffset(now);
      final tzName = now.timeZoneName.trim();
      if (tzName.isNotEmpty) {
        payload['timezone'] = tzName;
      }
    }

    if (shareLocale && uiLocale.trim().isNotEmpty) {
      payload['ui_locale'] = uiLocale.trim();
    }

    if (shareDevice) {
      payload['device'] = {
        'os': currentOsLabel(),
        'form_factor': currentFormFactor(),
      };
    }

    var effectiveStreet = street.trim();
    var effectivePostal = postalCode.trim();
    var effectiveCity = city.trim();
    var effectiveRegion = region.trim();
    var effectiveCountry = country.trim();
    var effectiveLat = latitude;
    var effectiveLon = longitude;

    // If the user typed a street/address without clicking a suggestion yet, resolve exact coords
    if ((shareLocation || shareWeather) &&
        (effectiveLat == null || effectiveLon == null) &&
        displayLabel.isNotEmpty) {
      final matches = await forwardGeocodeQuery(displayLabel, limit: 1);
      if (matches.isNotEmpty) {
        final best = matches.first;
        effectiveLat = best.latitude;
        effectiveLon = best.longitude;
        if (best.street.isNotEmpty) effectiveStreet = best.street;
        if (best.postalCode.isNotEmpty) effectivePostal = best.postalCode;
        if (best.city.isNotEmpty) effectiveCity = best.city;
        if (best.region.isNotEmpty) effectiveRegion = best.region;
        if (best.country.isNotEmpty) effectiveCountry = best.country;
      }
    }

    final hasLoc = effectiveCity.isNotEmpty ||
        effectiveStreet.isNotEmpty ||
        (effectiveLat != null && effectiveLon != null);
    if ((shareLocation || shareWeather) && hasLoc) {
      payload['location'] = {
        if (effectiveStreet.isNotEmpty) 'street': effectiveStreet,
        if (effectivePostal.isNotEmpty) 'postal_code': effectivePostal,
        if (effectiveCity.isNotEmpty) 'city': effectiveCity,
        if (effectiveRegion.isNotEmpty) 'region': effectiveRegion,
        if (effectiveCountry.isNotEmpty) 'country': effectiveCountry,
        'latitude': ?effectiveLat,
        'longitude': ?effectiveLon,
      };
    }

    if (shareWeather && hasLoc) {
      payload['include_weather'] = true;
    }

    if (shareClipboard) {
      try {
        final clipData = await Clipboard.getData(Clipboard.kTextPlain);
        final clipText = clipData?.text?.trim() ?? '';
        if (clipText.isNotEmpty) {
          payload['clipboard'] = clipText.length > 12000
              ? clipText.substring(0, 12000)
              : clipText;
        }
      } catch (_) {}
    }

    return payload.isEmpty ? null : payload;
  }
}
