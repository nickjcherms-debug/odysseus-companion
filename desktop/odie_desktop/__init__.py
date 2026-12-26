"""Odysseus desktop companion."""
import urllib.request

__version__ = "0.1.0"

# Cloudflare refuses Python's default "Python-urllib" identity (error 1010), so every
# call to the Morpheus Worker failed silently and sign-in never finished. Name the app instead.
_opener = urllib.request.build_opener()
_opener.addheaders = [("User-Agent", f"OdieDesktop/{__version__}")]
urllib.request.install_opener(_opener)
