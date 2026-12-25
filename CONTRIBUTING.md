# Contributing

The easiest way to help takes a minute: [vote](https://dominikkozak.github.io/FPS-AnimBench/#vote). For everything below you need a GitHub account.

## Add your model

1. Run all five public tasks, three attempts each. The command is in the [README](README.md#run-it-on-your-model); add `-p tasks -k 3`.
2. [Open an "Add a model" issue](https://github.com/DominikKozak/FPS-AnimBench/issues/new?template=add-model.yml) and attach a zip with `artifacts/workspace/scene.blend` and `verifier/reward.json` of every attempt.
3. We grade your scenes again. The grader always gives the same score for the same scene, so the numbers have to match. Then the model goes on the site, marked as a community run.

Three rules keep it fair:

- **Send every attempt**, also the bad ones. The score is the mean, never the best one.
- **Nobody helps the model.** No hints, no edits by hand, no changed briefs or limits.
- **Never attach the `agent/` folder.** It can contain your sign-in details.

## Add an agent program

Your model runs in a program that Harbor does not know? Look at [`agents/`](agents/), each adapter there is one short file. Send yours as a pull request.

## Suggest a task or report a wrong score

[Open an issue](https://github.com/DominikKozak/FPS-AnimBench/issues/new/choose). If the grader is wrong, a link from the player (key `C` copies it) shows us the exact frame.

## Change the code

Small pull requests are welcome; for bigger ones open an issue first. [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) shows where everything is. Before you send it:

```bash
uv sync
uv run pytest tests
```

A change to the tasks or the grader changes everybody's scores, so it can only come with a new version of the benchmark.

By contributing you agree that your code is shared under [MIT](LICENSE) and your 3D work under [CC BY 4.0](LICENSE-ASSETS).
