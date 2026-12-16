import 'package:flutter/material.dart';

/// Odie, drawn in code. [feeling] changes the eyes; [listening] lifts the head.
class Owl extends StatelessWidget {
  const Owl({super.key, required this.feeling, this.listening = false, this.size = 200});

  final String feeling;
  final bool listening;
  final double size;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      label: 'Odie the owl, feeling $feeling',
      image: true,
      child: AnimatedScale(
        scale: listening ? 1.06 : 1.0,
        duration: const Duration(milliseconds: 200),
        child: CustomPaint(size: Size.square(size), painter: _OwlPainter(feeling)),
      ),
    );
  }
}

class _OwlPainter extends CustomPainter {
  _OwlPainter(this.feeling);
  final String feeling;

  static const body = Color(0xFF2A3A55);
  static const belly = Color(0xFF3A4C6B);
  static const eyeWhite = Color(0xFFF4EBD8);
  static const pupil = Color(0xFF0B1320);
  static const beak = Color(0xFFE3B25A);

  @override
  void paint(Canvas canvas, Size size) {
    final s = size.width / 120;
    canvas.scale(s);
    final p = Paint();
    p.color = body;
    canvas.drawPath(Path()..moveTo(30, 40)..lineTo(38, 18)..lineTo(50, 34)..close(), p);
    canvas.drawPath(Path()..moveTo(90, 40)..lineTo(82, 18)..lineTo(70, 34)..close(), p);
    canvas.drawOval(Rect.fromCenter(center: const Offset(60, 66), width: 80, height: 84), p);
    p.color = belly;
    canvas.drawOval(Rect.fromCenter(center: const Offset(60, 80), width: 48, height: 48), p);

    for (final cx in [44.0, 76.0]) {
      p.color = eyeWhite;
      canvas.drawCircle(Offset(cx, 54), 15, p);
      p.color = pupil;
      switch (feeling) {
        case 'sleepy':
          canvas.drawRect(Rect.fromLTWH(cx - 10, 53, 20, 3), p);
          break;
        case 'happy':
          final arc = Paint()
            ..color = pupil
            ..style = PaintingStyle.stroke
            ..strokeWidth = 3.5
            ..strokeCap = StrokeCap.round;
          canvas.drawArc(Rect.fromCircle(center: Offset(cx, 58), radius: 7), 3.4, 2.6, false, arc);
          break;
        case 'lonely':
          canvas.drawCircle(Offset(cx, 58), 6, p);
          break;
        default:
          canvas.drawCircle(Offset(cx + 2, 54), 7, p);
          p.color = Colors.white;
          canvas.drawCircle(Offset(cx + 4, 51), 2.2, p);
      }
    }
    p.color = beak;
    canvas.drawPath(Path()..moveTo(55, 66)..lineTo(60, 76)..lineTo(65, 66)..close(), p);
  }

  @override
  bool shouldRepaint(_OwlPainter old) => old.feeling != feeling;
}
