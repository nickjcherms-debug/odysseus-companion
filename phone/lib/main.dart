import 'package:flutter/material.dart';

import 'app_state.dart';
import 'screens/chat_screen.dart';
import 'screens/odie_screen.dart';
import 'screens/pair_screen.dart';
import 'screens/settings_screen.dart';

const accent = Color(0xFFE3B25A);
const ground = Color(0xFF0B1320);
const panel = Color(0xFF111C2E);
const line = Color(0xFF2A3A55);
const muted = Color(0xFF9AA6B8);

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
      onPrimary: const Color(0xFF1A1206),
      surface: ground,
    );
    return MaterialApp(
      title: 'Odie',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        colorScheme: scheme,
        scaffoldBackgroundColor: ground,
        cardTheme: CardThemeData(
          color: panel,
          elevation: 0,
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
        ),
        navigationBarTheme: const NavigationBarThemeData(backgroundColor: Color(0xFF0E1726)),
        useMaterial3: true,
      ),
      home: ListenableBuilder(
        listenable: appState,
        builder: (context, _) {
          if (!appState.loaded) {
            return const Scaffold(body: Center(child: CircularProgressIndicator()));
          }
          return appState.paired ? const Shell() : const PairScreen();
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
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState s) {
    if (s == AppLifecycleState.resumed) {
      appState.pet.tick();
      appState.refreshLink();
    }
  }

  @override
  Widget build(BuildContext context) {
    final pages = [const OdieScreen(), const ChatScreen(), const SettingsScreen()];
    return Scaffold(
      body: SafeArea(child: IndexedStack(index: tab, children: pages)),
      bottomNavigationBar: NavigationBar(
        selectedIndex: tab,
        onDestinationSelected: (i) => setState(() => tab = i),
        destinations: const [
          NavigationDestination(icon: Icon(Icons.face_outlined), label: 'Odie'),
          NavigationDestination(icon: Icon(Icons.chat_bubble_outline), label: 'Chat'),
          NavigationDestination(icon: Icon(Icons.tune), label: 'Settings'),
        ],
      ),
    );
  }
}
