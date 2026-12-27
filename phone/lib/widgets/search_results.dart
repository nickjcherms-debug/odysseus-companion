import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

import '../main.dart';

/// Pictures and pages Morpheus found, under its answer. Tapping opens the picture's page or the link.
class SearchResults extends StatelessWidget {
  const SearchResults({super.key, this.images = const [], this.links = const []});

  final List<Map<String, String>> images;
  final List<Map<String, String>> links;

  static Future<void> open(String url) => launchUrl(Uri.parse(url), mode: LaunchMode.externalApplication);

  @override
  Widget build(BuildContext context) {
    if (images.isEmpty && links.isEmpty) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.only(top: 8),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        if (images.isNotEmpty)
          Wrap(spacing: 6, runSpacing: 6, children: [
            for (final im in images)
              Semantics(
                button: true,
                label: 'Picture: ${im['title'] ?? ''}${(im['by'] ?? '').isEmpty ? '' : ', by ${im['by']}'}',
                child: GestureDetector(
                  onTap: () => open(im['url']!),
                  child: ClipRRect(
                    borderRadius: BorderRadius.circular(10),
                    child: Image.network(im['thumb'] ?? im['url']!, width: 96, height: 96, fit: BoxFit.cover,
                        errorBuilder: (_, __, ___) => Container(width: 96, height: 96, color: line, child: const Icon(Icons.image_not_supported, color: muted))),
                  ),
                ),
              ),
          ]),
        for (final l in links)
          TextButton.icon(
            style: TextButton.styleFrom(padding: EdgeInsets.zero, alignment: Alignment.centerLeft),
            icon: const Icon(Icons.open_in_new, size: 16),
            label: Text(l['title'] ?? l['url']!, overflow: TextOverflow.ellipsis),
            onPressed: () => open(l['url']!),
          ),
        if (images.isNotEmpty) const Text('Openly licensed pictures from Openverse. Tap one for its page and credit.', style: TextStyle(fontSize: 11, color: muted)),
      ]),
    );
  }
}
