# Flutter Screenshots

Read when a Flutter UI change needs a real render — to check it, or to show it — and the app cannot simply be launched: no device, no simulator, a web build that will not compile, no desktop toolchain. A cloud session usually stands in exactly that spot.

## Sample photos

Lorem Picsum serves real photographs (from Unsplash) by URL. A seed pins the picture, so the same URL returns the same photo every time and a reshoot does not shuffle the screen:

```bash
mkdir -p photos && for i in 1 2 3 4 5 6 7 8; do
  curl -sSL -o "photos/p$i.jpg" "https://picsum.photos/seed/demo$i/800/800"
done
```

- Change the seed word for a different set; keep it for the same one.
- `/800/800` is width and height; square suits thumbnails and feeds.
- The photos fall under the Unsplash licence: free to use, commercial use included, no attribution required. Before shipping one in a store listing, find the original on Unsplash and confirm it.
- Keep them in the session's scratch folder, not in the project tree.

## Fonts for CJK and emoji

Flutter's test engine draws every glyph as a box unless a real font is loaded. GitHub's raw downloads are often refused through a sandbox proxy; the system package mirrors usually are not:

```bash
apt-get install -y fonts-noto-cjk fonts-noto-color-emoji
```

That leaves `NotoSansCJK-Regular.ttc` under `/usr/share/fonts/opentype/noto/` and `NotoColorEmoji.ttf` under `/usr/share/fonts/truetype/noto/`. A `.ttc` collection loads its first face (Japanese), close enough for Traditional or Simplified Chinese on a screenshot. Roboto and the Material icon font ship with the SDK in `$FLUTTER_ROOT/bin/cache/artifacts/material_fonts/`.

## Rendering through the test engine

When `flutter run` is out of reach, a throwaway widget test renders the app's real widgets with the same engine the device uses, and `matchesGoldenFile` with `--update-goldens` writes the frame to a PNG. Only the device is missing; the layout, the theme and the code under test are the real ones.

1. Put the harness in the project's `test/` folder, so it can import the app and the project's test support. Delete it before committing; it is a camera, not a test.
2. Load the fonts in `setUpAll` with `FontLoader`, one family each (`Roboto`, `MaterialIcons`, a CJK family, an emoji family), and name the CJK and emoji families in the theme's `fontFamilyFallback`.
3. Feed data through the app's own seams — a fake HTTP adapter, a fake image cache manager that answers each photo URL from the files above — rather than editing the app.
4. Size the view like a phone: `tester.view.physicalSize = const Size(1170, 2532)` with `devicePixelRatio = 3`. Shoot a 320 dp width as well; it is where layouts break.
5. Pump with real time in between, since image decoding needs it: `await tester.runAsync(() => Future.delayed(...))`, then `tester.pump(...)`, a few rounds.
6. Capture: `await expectLater(find.byType(MaterialApp), matchesGoldenFile(Uri.file('/abs/path/name.png')))`, run with `flutter test <file> --update-goldens`. An absolute file URI writes the shot outside the project.

## Pitfalls met

- **Black outlines on every card.** The test binding sets `debugDisableShadows = true`, which draws each elevation shadow as a solid black border. Set it to `false` before pumping and back to `true` after the capture — the binding checks it is restored.
- **`MissingPluginException` from `path_provider`.** A cache manager asks for a storage folder the test host lacks. Mock the channel to answer with a scratch directory: `TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), (_) async => dir)`.
- **"A Timer is still pending" after the shot.** The app left a timer running when the tree was torn down. The run reports a failure, but the PNG was written before it; for a throwaway camera, check the file and move on.
- **A drag that scrolls nothing.** `find.byType(Scrollable).last` may be a horizontal page view. Pick the vertical one: `find.byWidgetPredicate((w) => w is Scrollable && w.axisDirection == AxisDirection.down)`.
- **A web build that will not compile.** Any dependency on `dart:ffi` (a native database, for one) fails `flutter build web` outright; go straight to the test engine rather than patching the build.
