The first packaged release of Chess Review: a private, local game review for chess.com and
Lichess players that turns your mistakes into training.

**New since the source-only 3.0.0**
- Your rating is worked out from your own recent games, and the review shows who had the
  initiative through the game.
- More clocks to choose from when you play Maia, and reviews of those games name the Maia
  level you played.
- Follow Palette: with the Palette theme switcher installed, the app's colours follow it.

**Steadier and easier to use**
- Everything clickable can be reached with Tab and shows a clear focus ring; tabs move with
  the arrow keys.
- Actions for ticked games sit in a bar at the foot of the window; date, tag and rating filters
  sit behind "More filters", which shows how many are on.
- In a narrow window the evaluation graph sits beside the board, and its phase labels stay
  inside it.
- Many fixes for answers that arrive late: Sync, notes, puzzles, openings, Insights and
  Settings no longer write onto a screen you have since left, lose your cursor or replace a
  newer answer with an older one.
- Buttons that used to fail silently now say what went wrong. A failed Convert move is taken
  back so you can play it again.
- Saving no longer freezes the app for seconds, a damaged backup no longer stops it from
  starting, and a restore refuses a backup with no games in it.

**Install:** `brew install --cask praddy-31/tap/chess-review` (run `brew trust --cask
praddy-31/tap/chess-review` first on Homebrew 7); it installs Stockfish too. Or download the
DMG below and run `brew install stockfish`. Apple silicon, macOS 11 or later. Chess Review is
ad-hoc signed, not notarised: allow it once in System Settings → Privacy & Security → Open
Anyway. Windows and Linux: build from source (see the guide).
