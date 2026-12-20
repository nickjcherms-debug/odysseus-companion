import 'package:flutter/material.dart';

/// Odie, the pink liquid-light shapeshifter, drawn in code from the approved design
/// (a 200x200 drop with a soft glow and an expressive face). [face] is one of
/// neutral, happy, thinking, listening, confused, proud or sleepy.
class OdieCharacter extends StatelessWidget {
  const OdieCharacter({super.key, this.face = 'neutral', this.size = 200, this.color = odiePink});

  static const odiePink = Color(0xFFFF4FA3);
  final String face;
  final double size;
  final Color color;

  /// The pet's feeling (pet.dart) shown as one of Odie's faces.
  static String faceFor(String feeling) => switch (feeling) {
        'happy' => 'happy',
        'sleepy' => 'sleepy',
        'lonely' => 'confused',
        _ => 'neutral',
      };

  @override
  Widget build(BuildContext context) => Semantics(
        label: 'Odie, looking $face',
        image: true,
        child: AnimatedSwitcher(
          duration: const Duration(milliseconds: 220),
          transitionBuilder: (child, a) => ScaleTransition(scale: Tween(begin: .92, end: 1.0).animate(a), child: child),
          child: CustomPaint(key: ValueKey(face), size: Size.square(size), painter: _OdiePainter(face, color)),
        ),
      );
}

class _OdiePainter extends CustomPainter {
  _OdiePainter(this.face, this.body);
  final String face;
  final Color body;

  static const white = Color(0xFFFFFFFF);
  static const dark = Color(0xFF1A0B14);
  static final drop = Path()
    ..moveTo(100, 28)
    ..cubicTo(118, 58, 150, 88, 150, 122)
    ..arcToPoint(const Offset(50, 122), radius: const Radius.circular(50))
    ..cubicTo(50, 88, 82, 58, 100, 28)
    ..close();

  final _line = Paint()
    ..color = white
    ..style = PaintingStyle.stroke
    ..strokeWidth = 3.5
    ..strokeCap = StrokeCap.round
    ..strokeJoin = StrokeJoin.round;

  void _stroke(Canvas c, Path p, [double w = 3.5]) => c.drawPath(p, _line..strokeWidth = w);
  void _seg(Canvas c, double x1, double y1, double x2, double y2) => _stroke(c, Path()..moveTo(x1, y1)..lineTo(x2, y2));
  void _cap(Canvas c, double x, double y, [double h = 26]) => c.drawRRect(
      RRect.fromRectAndRadius(Rect.fromLTWH(x, y, 10, h), const Radius.circular(5)), Paint()..color = white);
  void _arcEye(Canvas c, double x, double y, {bool down = false}) =>
      _stroke(c, Path()..moveTo(x, y)..relativeQuadraticBezierTo(6, down ? 4 : -11, 12, 0), 5);
  void _spark(Canvas c, double cx, double cy, double s, double opacity) {
    const pts = [(0, -10), (3, -3), (10, 0), (3, 3), (0, 10), (-3, 3), (-10, 0), (-3, -3)];
    final p = Path()..moveTo(cx, cy - 10 * s);
    for (final (x, y) in pts.skip(1)) {
      p.lineTo(cx + x * s, cy + y * s);
    }
    c.drawPath(p..close(), Paint()..color = const Color(0xFFFFF4FA).withValues(alpha: opacity));
  }

  @override
  void paint(Canvas c, Size size) {
    c.scale(size.width / 200);
    c.drawPath(drop, Paint()
      ..color = body.withValues(alpha: .8)
      ..maskFilter = const MaskFilter.blur(BlurStyle.normal, 9));
    c.drawPath(drop, Paint()..color = body);
    c.drawOval(Rect.fromCenter(center: const Offset(80, 88), width: 16, height: 28), Paint()..color = white.withValues(alpha: .35));
    c.drawOval(Rect.fromCenter(center: const Offset(100, 186), width: 88, height: 10), Paint()..color = body.withValues(alpha: .35));
    _face(c);
    if (face != 'sleepy') _spark(c, 100, 156, .8, 1);
  }

  // Positions follow the design: eyes at y 98, left eye x 84, right eye x 106.
  void _face(Canvas c) {
    switch (face) {
      case 'happy':
        _arcEye(c, 83, 112);
        _arcEye(c, 107, 112);
        _seg(c, 82, 94, 94, 91);
        _seg(c, 106, 91, 118, 94);
        final mouth = Path()..moveTo(89, 126)..relativeQuadraticBezierTo(11, 15, 22, 0)..close();
        c.drawPath(mouth, Paint()..color = dark);
        _stroke(c, mouth, 3);
      case 'thinking':
        _cap(c, 87, 94, 20);
        _cap(c, 109, 94, 20);
        _seg(c, 82, 87, 94, 87);
        _seg(c, 106, 81, 118, 85);
        _seg(c, 97, 134, 107, 132);
        for (var i = 0; i < 3; i++) {
          c.drawCircle(Offset(138 + i * 9, 72 - i * 8), 3.0 + i, Paint()..color = white.withValues(alpha: .5 + i * .2));
        }
      case 'listening':
        _cap(c, 84, 95, 31);
        _cap(c, 106, 95, 31);
        _seg(c, 82, 84, 94, 82);
        _seg(c, 106, 82, 118, 84);
        c.drawCircle(const Offset(100, 138), 4.5, Paint()..color = dark);
        c.drawCircle(const Offset(100, 138), 4.5, _line..strokeWidth = 3);
      case 'confused':
        _cap(c, 84, 98);
        _cap(c, 106, 103, 20);
        _seg(c, 82, 85, 94, 90);
        _seg(c, 106, 94, 118, 92);
        _stroke(c, Path()..moveTo(91, 135)..quadraticBezierTo(95.5, 130, 100, 135)..quadraticBezierTo(104.5, 140, 109, 135));
      case 'proud':
        _arcEye(c, 83, 110);
        _arcEye(c, 107, 110);
        _seg(c, 82, 88, 94, 85);
        _seg(c, 106, 85, 118, 88);
        _stroke(c, Path()..moveTo(90, 130)..relativeQuadraticBezierTo(10, 9, 20, 0));
        _spark(c, 48, 62, .7, .8);
        _spark(c, 150, 74, .55, .7);
        _spark(c, 140, 158, .45, .6);
      case 'sleepy':
        _arcEye(c, 83, 108, down: true);
        _arcEye(c, 107, 108, down: true);
        _seg(c, 82, 94, 94, 94);
        _seg(c, 106, 94, 118, 94);
        _stroke(c, Path()..moveTo(95, 133)..relativeQuadraticBezierTo(5, 3, 10, 0));
      default: // neutral
        _cap(c, 84, 98);
        _cap(c, 106, 98);
        _seg(c, 82, 90, 94, 88);
        _seg(c, 106, 88, 118, 90);
        _stroke(c, Path()..moveTo(93, 132)..relativeQuadraticBezierTo(7, 6, 14, 0));
    }
  }

  @override
  bool shouldRepaint(_OdiePainter old) => old.face != face || old.body != body;
}
