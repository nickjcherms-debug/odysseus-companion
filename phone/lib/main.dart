import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'app_state.dart';
import 'screens/chat_screen.dart';
import 'screens/odie_screen.dart';
import 'screens/pair_screen.dart';
import 'screens/settings_screen.dart';
import 'screens/widgets_screen.dart';

// The approved pink design: Morpheus's body color on a near-black, faintly plum ground.
const accent = Color(0xFFFF4FA3);
const onAccent = Color(0xFF1A0B14);
const ground = Color(0xFF0C0A10);
const panel = Color(0xFF15121A);
const line = Color(0xFF241F2A);
const muted = Color(0xFFABA3B5);
const textColor = Color(0xFFF4EEF6);

final appState = AppState();

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  appState.load();
  runApp(const OdieApp());
}

class OdieApp extends StatelessWidget {
  const OdieApp({super.key});

  @override
  Widget build(BuildContext context) {
    final scheme = ColorScheme.fromSeed(
      seedColor: accent,
      brightness: Brightness.dark,
      primary: accent,
      onPrimary: onAccent,
      onSurface: textColor,
      surface: ground,
    );
    return MaterialApp(
      title: 'Morph',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        colorScheme: scheme,
        scaffoldBackgroundColor: ground,
        cardTheme: CardThemeData(
          color: panel,
          elevation: 0,
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16), side: const BorderSide(color: line)),
        ),
        navigationBarTheme: const NavigationBarThemeData(backgroundColor: Color(0xFF0F0D13), indicatorColor: Color(0x33FF4FA3)),
        useMaterial3: true,
      ),
      // Simple mode makes all text a quarter bigger, on top of the phone's own text size.
      builder: (context, child) => ListenableBuilder(
        listenable: appState,
        builder: (context, _) {
          final mq = MediaQuery.of(context);
          return MediaQuery(
            data: appState.simpleMode ? mq.copyWith(textScaler: TextScaler.linear(mq.textScaler.scale(1) * 1.25)) : mq,
            child: child!,
          );
        },
      ),
      home: ListenableBuilder(
        listenable: appState,
        builder: (context, _) {
          if (!appState.loaded) {
            return const Scaffold(body: Center(child: CircularProgressIndicator()));
          }
          return appState.ready ? const Shell() : const PairScreen();
        },
      ),
    );
  }
}

class Shell extends StatefulWidget {
  const Shell({super.key});
  @override
  State<Shell> createState() => _ShellState();
}

class _ShellState extends State<Shell> with WidgetsBindingObserver {
  int tab = 0;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    appState.addListener(_offerUndo);
    _takeShared();
  }

  // Widgets go live at once; Undo is the safety net. A new or asked-for widget opens its tab.
  void _offerUndo() {
    if ((appState.showWidget != null || appState.justAdded != null) && mounted) {
      final widgetsTab = appState.simpleMode ? 1 : 2;
      if (tab != widgetsTab) setState(() => tab = widgetsTab);
      appState.showWidget ??= appState.justAdded?['id'] as String?;
    }
    final w = appState.justAdded;
    if (w == null || !mounted) return;
    appState.justAdded = null;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(
      content: Text('Added "${w['title']}" to Widgets'),
      duration: const Duration(seconds: 8),
      action: SnackBarAction(label: 'Undo', onPressed: () => appState.removeWidget('${w['id']}')),
    ));
  }

  // Text shared to Morpheus from another app: it waits in the chat box for your question.
  // In simple mode (no Chat tab) Morpheus answers about it right away.
  Future<void> _takeShared() async {
    String? text;
    try {
      text = await const MethodChannel('odie/share').invokeMethod<String>('takeShared');
    } on MissingPluginException {
      return;  // tests and non-Android builds
    } on PlatformException {
      return;
    }
    if (text == null || text.trim().isEmpty || !mounted) return;
    final shared = text.trim();
    if (appState.simpleMode) {
      setState(() => tab = 0);
      appState.send('Tell me about this: $shared');
    } else {
      setState(() => tab = 1);
      appState.shareIntoChat(shared);
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    appState.removeListener(_offerUndo);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState s) {
    if (s == AppLifecycleState.resumed) {
      appState.pet.tick();
      appState.refreshLink();
      appState.watchPictures(true);
      _takeShared();
    } else if (s == AppLifecycleState.paused) {
      appState.watchPictures(false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: appState,
      builder: (context, _) {
        // Simple mode: just talk to Morpheus, and Settings.
        final simple = appState.simpleMode;
        final pages = [const OdieScreen(), if (!simple) const ChatScreen(), const WidgetsScreen(), const SettingsScreen()];
        final shown = tab.clamp(0, pages.length - 1);
        return Scaffold(
          body: SafeArea(child: IndexedStack(index: shown, children: pages)),
          bottomNavigationBar: NavigationBar(
            selectedIndex: shown,
            onDestinationSelected: (i) => setState(() => tab = i),
            destinations: [
              const NavigationDestination(icon: Icon(Icons.face_outlined), label: 'Morpheus'),
              if (!simple) const NavigationDestination(icon: Icon(Icons.chat_bubble_outline), label: 'Chat'),
              const NavigationDestination(icon: Icon(Icons.dashboard_customize_outlined), label: 'Widgets'),
              const NavigationDestination(icon: Icon(Icons.tune), label: 'Settings'),
            ],
          ),
        );
      },
    );
  }
}
