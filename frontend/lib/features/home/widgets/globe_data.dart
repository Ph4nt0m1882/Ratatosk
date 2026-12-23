import 'dart:math' as math;

import 'package:material_ui/material_ui.dart';

/// A stylized, chunky ("bien enflé") continent polygon stored in geographic
/// `(lonDeg, latDeg)` coordinates so it projects smoothly onto a true 3D sphere.
class GlobeContinent {
  const GlobeContinent({
    required this.id,
    required this.anchorLonDeg,
    required this.anchorLatDeg,
    required this.coords,
  });

  final String id;
  final double anchorLonDeg;
  final double anchorLatDeg;
  final List<(double, double)> coords;
}

/// Chunky, softly-rounded stylized world continents matching the flat globe icon aesthetic:
/// Resting view (`centerLonDeg = -32`, `restCenterLatDeg = 14`) places North & South America
/// on the left, Greenland cleanly at top-center, and Europe + Africa on the right — while
/// rotating 360° smoothly reveals Asia, Australia, and Pacific islands with zero sharp kinks!
abstract final class GlobeWorldData {
  static const double restCenterLonDeg = -32.0;
  static const double restCenterLatDeg = 14.0;
  static const double diveTargetLonDeg = 18.0;
  static const double diveTargetLatDeg = 2.0;
  static const double axialTiltRad = 0.06;

  static const List<GlobeContinent> continents = [
    // North & Central America (chunky rounded silhouette)
    GlobeContinent(
      id: 'north_america',
      anchorLonDeg: -96,
      anchorLatDeg: 38,
      coords: [
        (-146, 56), (-122, 62), (-90, 60), (-62, 50), (-54, 36),
        (-68, 26), (-80, 14), (-96, 14), (-112, 24), (-130, 34), (-144, 46),
      ],
    ),
    // South America (bold rounded teardrop)
    GlobeContinent(
      id: 'south_america',
      anchorLonDeg: -58,
      anchorLatDeg: -20,
      coords: [
        (-80, 6), (-60, 8), (-40, -2), (-34, -18), (-44, -36),
        (-58, -54), (-68, -56), (-76, -38), (-78, -20), (-84, -4),
      ],
    ),
    // Greenland (softly rounded northern island cleanly separated from Americas & Europe)
    GlobeContinent(
      id: 'greenland',
      anchorLonDeg: -34,
      anchorLatDeg: 64,
      coords: [
        (-48, 74), (-32, 78), (-16, 72), (-20, 56), (-34, 52), (-46, 60),
      ],
    ),
    // Africa (bold, unmistakable central dive continent!)
    GlobeContinent(
      id: 'africa',
      anchorLonDeg: 18,
      anchorLatDeg: 0,
      coords: [
        (-16, 12), (-8, 28), (14, 30), (34, 24), (48, 10),
        (44, -10), (34, -32), (20, -40), (8, -26), (6, -6),
        (-8, 0), (-16, 4),
      ],
    ),
    // Europe + Asia (organic chunky landmass with clear rounded Mediterranean gulf)
    GlobeContinent(
      id: 'eurasia',
      anchorLonDeg: 74,
      anchorLatDeg: 48,
      coords: [
        (-8, 42), (4, 54), (22, 66), (56, 72), (104, 72),
        (146, 66), (170, 54), (160, 38), (142, 24), (128, 12),
        (110, 6), (98, 18), (82, 6), (66, 22), (48, 18),
        (36, 36), (18, 38), (4, 40),
      ],
    ),
    // Australia + Oceania (bold rounded southern landmass)
    GlobeContinent(
      id: 'australia',
      anchorLonDeg: 142,
      anchorLatDeg: -26,
      coords: [
        (116, -22), (134, -10), (156, -12), (168, -26),
        (158, -42), (136, -40), (118, -32),
      ],
    ),
    // Stylized Pacific Islands (rounded cluster balancing the Pacific hemisphere)
    GlobeContinent(
      id: 'pacific_islands',
      anchorLonDeg: -164,
      anchorLatDeg: -18,
      coords: [
        (-176, -14), (-164, -8), (-152, -16), (-158, -28), (-172, -26),
      ],
    ),
  ];

  /// 2-pass Chaikin corner-cutting in geographic space produces silky, bulbous,
  /// hand-drawn organic coastlines matching the Flow reference aesthetic!
  static List<(double, double)> _smoothChaikin(List<(double, double)> pts) {
    var cur = pts;
    for (var pass = 0; pass < 2; pass++) {
      final next = <(double, double)>[];
      final n = cur.length;
      for (var i = 0; i < n; i++) {
        final a = cur[i];
        final b = cur[(i + 1) % n];
        next.add((a.$1 * 0.75 + b.$1 * 0.25, a.$2 * 0.75 + b.$2 * 0.25));
        next.add((a.$1 * 0.25 + b.$1 * 0.75, a.$2 * 0.25 + b.$2 * 0.75));
      }
      cur = next;
    }
    return cur;
  }

  static final Map<String, List<(double, double)>> _smoothedCache = {
    for (final c in continents) c.id: _smoothChaikin(c.coords),
  };

  /// Project `(lonDeg, latDeg)` onto the 2D unit disk with view center `(centerLonDeg, centerLatDeg)`.
  static (double, double, double) projectPoint(
    double lonDeg,
    double latDeg, {
    required double centerLonDeg,
    double centerLatDeg = restCenterLatDeg,
  }) {
    final dLon = (lonDeg - centerLonDeg) * math.pi / 180.0;
    final lat = latDeg * math.pi / 180.0;
    final lat0 = centerLatDeg * math.pi / 180.0;

    final cosLat = math.cos(lat);
    final sinLat = math.sin(lat);
    final cosLat0 = math.cos(lat0);
    final sinLat0 = math.sin(lat0);

    final x = cosLat * math.sin(dLon);
    final y = -(cosLat0 * sinLat - sinLat0 * cosLat * math.cos(dLon));
    final z = sinLat0 * sinLat + cosLat0 * cosLat * math.cos(dLon);
    return (x, y, z);
  }

  /// Builds a silky, rounded, horizon-clamped `Path` for [continent] at `(centerLonDeg, centerLatDeg)`.
  static Path? buildContinentPath(
    GlobeContinent continent, {
    required double centerLonDeg,
    required Offset center,
    required double radius,
    double centerLatDeg = restCenterLatDeg,
  }) {
    final dense = _smoothedCache[continent.id]!;
    final projected = <Offset>[];
    var visibleCount = 0;

    for (final (lon, lat) in dense) {
      var (x, y, z) = projectPoint(
        lon,
        lat,
        centerLonDeg: centerLonDeg,
        centerLatDeg: centerLatDeg,
      );
      if (z > 0.0) {
        visibleCount++;
      } else {
        // Clamp back-hemisphere vertices smoothly onto the exact spherical horizon (r = 1.0)
        // so there is zero jump/notch and the bold outer globe ring seals the edge cleanly.
        final norm = math.sqrt(x * x + y * y);
        if (norm > 1e-5) {
          x /= norm;
          y /= norm;
        }
      }
      projected.add(Offset(center.dx + x * radius, center.dy + y * radius));
    }

    if (visibleCount < 3 || projected.length < 3) return null;
    return _buildSmoothClosedPath(projected);
  }

  static Path _buildSmoothClosedPath(List<Offset> pts) {
    final n = pts.length;
    final path = Path();
    final firstMid = Offset(
      (pts[n - 1].dx + pts[0].dx) * 0.5,
      (pts[n - 1].dy + pts[0].dy) * 0.5,
    );
    path.moveTo(firstMid.dx, firstMid.dy);
    for (var i = 0; i < n; i++) {
      final cur = pts[i];
      final next = pts[(i + 1) % n];
      final mid = Offset((cur.dx + next.dx) * 0.5, (cur.dy + next.dy) * 0.5);
      path.quadraticBezierTo(cur.dx, cur.dy, mid.dx, mid.dy);
    }
    path.close();
    return path;
  }

  static GlobeContinent get diveContinent =>
      continents.firstWhere((c) => c.id == 'africa');
}
