import 'dart:math' as math;

import 'package:flutter/material.dart';

/// Morpheus folded into a widget's shape (water cup, clock, book...), as on the round-screen mockups.
/// Same shapes as firmware/tools/make_faces.py draws for the round screen, in a 200x200 box.
class OdieShape extends StatelessWidget {
  const OdieShape(this.icon, {super.key, this.size = 80});

  static const icons = ['drop', 'cup', 'check', 'clock', 'card', 'note', 'sun', 'book', 'heart', 'star'];
  final String icon;
  final double size;

  @override
  Widget build(BuildContext context) =>
      ExcludeSemantics(child: CustomPaint(size: Size.square(size), painter: _ShapePainter(icons.contains(icon) ? icon : 'drop')));
}

class _ShapePainter extends CustomPainter {
  _ShapePainter(this.icon);
  final String icon;

  static const pink = Color(0xFFFF4FA3);
  static const white = Color(0xFFFFFFFF);
  static const dark = Color(0xFF1A0B14);

  Paint get _fill => Paint()..color = pink;
  Paint _line([double w = 3.5, Color color = white]) => Paint()
    ..color = color
    ..style = PaintingStyle.stroke
    ..strokeWidth = w
    ..strokeCap = StrokeCap.round
    ..strokeJoin = StrokeJoin.round;

  void _eyes(Canvas c, double x1, double x2, double y, [double h = 22, double w = 10]) {
    for (final x in [x1, x2]) {
      c.drawRRect(RRect.fromRectAndRadius(Rect.fromLTWH(x, y, w, h), Radius.circular(w / 2)), Paint()..color = white);
    }
  }

  void _smile(Canvas c, double y) => c.drawPath(Path()..moveTo(93, y)..relativeQuadraticBezierTo(7, 6, 14, 0), _line());

  Path get _body => switch (icon) {
        'cup' => Path()..addRRect(RRect.fromLTRBR(52, 62, 132, 162, const Radius.circular(14))),
        'check' => Path()..addOval(Rect.fromCircle(center: const Offset(100, 108), radius: 62)),
        'clock' => Path()..addOval(Rect.fromCircle(center: const Offset(100, 108), radius: 64)),
        'card' => Path()..addRRect(RRect.fromLTRBR(58, 32, 142, 158, const Radius.circular(10))),
        'note' => Path()
          ..moveTo(118, 40)
          ..lineTo(150, 32)
          ..lineTo(150, 54)
          ..lineTo(124, 61)
          ..lineTo(124, 132)
          ..arcToPoint(const Offset(112, 113), radius: const Radius.elliptical(26, 22), largeArc: true)
          ..lineTo(112, 46)
          ..close(),
        'sun' => Path()..addOval(Rect.fromCircle(center: const Offset(100, 108), radius: 44)),
        'book' => Path()
          ..moveTo(100, 70)
          ..quadraticBezierTo(70, 56, 36, 64)
          ..lineTo(36, 152)
          ..quadraticBezierTo(70, 144, 100, 158)
          ..quadraticBezierTo(130, 144, 164, 152)
          ..lineTo(164, 64)
          ..quadraticBezierTo(130, 56, 100, 70)
          ..close(),
        'heart' => Path()
          ..moveTo(100, 162)
          ..cubicTo(36, 122, 36, 58, 76, 56)
          ..cubicTo(90, 55, 98, 64, 100, 74)
          ..cubicTo(102, 64, 110, 55, 124, 56)
          ..cubicTo(164, 58, 164, 122, 100, 162)
          ..close(),
        'star' => _star(),
        _ => Path()
          ..moveTo(100, 28)
          ..cubicTo(118, 58, 150, 88, 150, 122)
          ..arcToPoint(const Offset(50, 122), radius: const Radius.circular(50))
          ..cubicTo(50, 88, 82, 58, 100, 28)
          ..close(),
      };

  static Path _star() {
    final p = Path();
    for (var i = 0; i < 10; i++) {
      final r = i.isEven ? 76.0 : 34.0;
      final a = -math.pi / 2 + i * math.pi / 5;
      final pt = Offset(100 + r * math.cos(a), 114 + r * math.sin(a));
      i == 0 ? p.moveTo(pt.dx, pt.dy) : p.lineTo(pt.dx, pt.dy);
    }
    return p..close();
  }

  @override
  void paint(Canvas c, Size size) {
    c.scale(size.width / 200);
    final body = _body;
    c.drawPath(body, Paint()
      ..color = pink.withValues(alpha: .8)
      ..maskFilter = const MaskFilter.blur(BlurStyle.normal, 9));
    c.drawPath(body, _fill);
    switch (icon) {
      case 'cup':
        c.drawArc(Rect.fromCircle(center: const Offset(134, 112), radius: 20), -math.pi / 2, math.pi, false, _line(10, pink));
        for (final x in [80.0, 104.0]) {
          c.drawPath(Path()..moveTo(x, 50)..quadraticBezierTo(x - 8, 40, x, 30), _line(3.5, white.withValues(alpha: .6)));
        }
        _eyes(c, 76, 98, 96);
        _smile(c, 132);
      case 'check':
        _eyes(c, 84, 106, 78);
        c.drawPath(Path()..moveTo(82, 124)..lineTo(95, 137)..lineTo(120, 112), _line(6));
      case 'clock':
        c.drawCircle(const Offset(100, 108), 51, Paint()..color = dark);
        _eyes(c, 86, 106, 72, 18, 8);
        c.drawLine(const Offset(100, 112), const Offset(100, 96), _line(4));
        c.drawLine(const Offset(100, 112), const Offset(120, 122), _line(4));
      case 'card':
        c.drawRRect(RRect.fromLTRBR(66, 42, 134, 96, const Radius.circular(5)), Paint()..color = dark);
        _eyes(c, 88, 104, 56, 22, 9);
        final l = _line(4, white.withValues(alpha: .6));
        c.drawLine(const Offset(68, 108), const Offset(130, 108), l);
        c.drawLine(const Offset(68, 120), const Offset(122, 120), l);
      case 'note':
        _eyes(c, 73, 91, 124, 18, 8);
      case 'sun':
        for (var i = 0; i < 8; i++) {
          final a = i * math.pi / 4;
          c.drawLine(Offset(100 + 58 * math.cos(a), 108 + 58 * math.sin(a)), Offset(100 + 76 * math.cos(a), 108 + 76 * math.sin(a)),
              _line(9, pink));
        }
        _eyes(c, 84, 106, 90);
        _smile(c, 126);
      case 'book':
        c.drawLine(const Offset(100, 74), const Offset(100, 154), _line(3, dark));
        _eyes(c, 82, 108, 92);
        _smile(c, 130);
      case 'heart':
        _eyes(c, 84, 106, 86);
        _smile(c, 122);
      case 'star':
        _eyes(c, 86, 104, 98, 18, 9);
        _smile(c, 128);
      default:  // drop: Morpheus's own shape
        c.drawOval(Rect.fromCenter(center: const Offset(80, 88), width: 16, height: 28), Paint()..color = white.withValues(alpha: .35));
        _eyes(c, 84, 106, 98, 26);
        _smile(c, 132);
    }
  }

  @override
  bool shouldRepaint(_ShapePainter old) => old.icon != icon;
}
