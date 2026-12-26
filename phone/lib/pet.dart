import 'dart:math';

/// Morpheus's simple personality: mood rises when you talk and drifts back over
/// time, energy follows the clock and drops with use, chattiness is a setting.
class PetState {
  PetState({this.mood = 0.6, this.energy = 0.8, this.chattiness = 0.4, DateTime? updated})
      : updated = updated ?? DateTime.now();

  double mood;
  double energy;
  double chattiness;
  DateTime updated;

  static const _restingMood = 0.55;

  /// Brings mood and energy up to date with the clock.
  void tick([DateTime? now]) {
    now ??= DateTime.now();
    final hours = now.difference(updated).inMinutes / 60.0;
    if (hours <= 0) return;
    // Mood drifts halfway back to resting every 3 hours.
    final keep = pow(0.5, hours / 3).toDouble();
    mood = _restingMood + (mood - _restingMood) * keep;
    // Energy recovers at night (11 PM–6 AM) and slowly fades by day.
    final night = now.hour >= 23 || now.hour < 6;
    energy = (energy + (night ? 0.15 : -0.03) * hours).clamp(0.1, 1.0);
    updated = now;
  }

  void onConversation([DateTime? now]) {
    tick(now);
    mood = min(1.0, mood + 0.08);
    energy = max(0.1, energy - 0.02);
  }

  String get feeling {
    if (energy < 0.25) return 'sleepy';
    if (mood > 0.8) return 'happy';
    if (mood > 0.5) return 'curious';
    if (mood > 0.35) return 'calm';
    return 'lonely';
  }

  /// How long replies should be, as a hint to the server.
  String get lengthHint => chattiness < 0.34
      ? 'Keep your answer to one or two short sentences.'
      : chattiness > 0.67
          ? ''
          : 'Keep your answer brief.';

  Map<String, dynamic> toJson() => {
        'mood': mood,
        'energy': energy,
        'chattiness': chattiness,
        'updated': updated.toIso8601String(),
      };

  static PetState fromJson(Map<String, dynamic> j) => PetState(
        mood: (j['mood'] as num?)?.toDouble() ?? 0.6,
        energy: (j['energy'] as num?)?.toDouble() ?? 0.8,
        chattiness: (j['chattiness'] as num?)?.toDouble() ?? 0.4,
        updated: DateTime.tryParse('${j['updated']}') ?? DateTime.now(),
      );
}
