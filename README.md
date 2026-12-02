# Chess Review

Chess Review is a desktop app for chess.com and Lichess players that reviews their games on their own computer and builds training from their mistakes.

## About

Knowing where a game went wrong is only half of the work. The other half is practising it, and that is easy to leave to chance once the review is closed. Chess Review is a private, local stand-in for chess.com's Game Review that carries on from there: the mistakes in your own games become the positions and openings you practise. There is no account to create, and nothing is fetched or analysed until you ask.

## Your games stay on your computer

Games, reviews and settings are kept in one folder. There is no account, telemetry or cloud service. The app uses the internet to sync your games, to fetch a game link you paste, for links you open, and for the Lichess opening explorer if you switch it on. It never syncs, analyses or checks for updates on its own.

## Reviewing a game

Enter your chess.com or Lichess username and press **Sync**, or paste a game with **Add games**. Tick the games you want, press **Analyse selected**, then open one to step through its moves, each with a label, a verdict in plain words and the better line where there is one.

## Installation

Chess Review needs a Mac with Apple silicon and macOS 11 or later. With [Homebrew](https://brew.sh):

```bash
brew trust --cask praddy-31/tap/chess-review
brew install --cask praddy-31/tap/chess-review    # also installs Stockfish
```

Or download the `.dmg` from [Releases](https://github.com/praddy-31/chess-review/releases), drag **Chess Review** to Applications and run `brew install stockfish`. The app isn't notarised, so macOS refuses the first open: see the [guide](docs/GUIDE.md#install) for the one-line fix. Windows and Linux users build it from source ([guide](docs/GUIDE.md#build-from-source)).

## Highlights

- Every move graded, with key moments, an evaluation graph and your use of the clock.
- Puzzles from your analysed games, which come back at spaced intervals.
- Opening lines to study, taken from your games or from named openings.
- Winning positions you let slip, to play out again.
- Insights into where your points go, with an optional weekly study plan.
- With Maia, a neural network trained on human games: games against an opponent that plays like people at a chosen rating.

## Limits

- Developed and tested on a Mac. Windows and Linux builds are community-supported.
- Stockfish is installed separately. Maia also needs lc0, the program that runs it, and its own downloaded files.
- Analysis takes time: ten games need a few minutes.
- The Lichess opening explorer needs your own Lichess token.

## Documentation

| Document | What it covers |
|---|---|
| [Guide](docs/GUIDE.md) | Features, installation, privacy, your data, building and tests |
| [Grading rules](docs/GRADING.md) | What each label, puzzle and schedule means |
| [Architecture](docs/ARCHITECTURE.md) | How the app is put together |
| [Changelog](CHANGELOG.md) | What each milestone added |
| [Contributing](CONTRIBUTING.md) | Bug reports, ideas and code |

## Acknowledgements and licence

Analysis is done by [Stockfish](https://stockfishchess.org) through [python-chess](https://github.com/niklasf/python-chess). The win chance and game phase rules and the opening list come from Lichess. Human-like play comes from [Maia](https://github.com/CSSLab/maia-chess).

Chess Review is free software under the [GNU General Public License v3.0](LICENSE). Bundled fonts, pieces and data keep [their own licences](docs/GUIDE.md#licences-of-bundled-assets).
