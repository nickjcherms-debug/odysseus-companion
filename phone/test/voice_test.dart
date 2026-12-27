import 'package:flutter_test/flutter_test.dart';
import 'package:odie/voice.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('listening ends when Android stops without a final result (silence, no match, an error)', () {
    final v = VoiceService();
    final done = <String>[];
    v.beginForTest(done.add);
    expect(v.listening, isTrue);
    v.statusForTest('listening');
    expect(done, isEmpty);
    v.statusForTest('done');  // no words heard: the button must come back
    expect(v.listening, isFalse);
    expect(done, ['']);
    v.statusForTest('notListening');
    expect(done, [''], reason: 'only once');

    v.beginForTest(done.add);
    v.partialForTest('add milk');
    v.errorForTest();
    expect(done, ['', 'add milk'], reason: 'what was heard before the error still counts');
  });
}
