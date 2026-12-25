<h1 align="center">FPS-AnimBench</h1>

<p align="center"><b>Can AI animate a hand that actually holds the weapon?</b><br>AI agents animate a pistol in Blender, using only code. A grader checks the physics. You decide what feels right.</p>

<p align="center">
  <a href="https://dominikkozak.github.io/FPS-AnimBench/#vote"><img src="docs/duel.gif" width="800" alt="Two animations of the same reload side by side. People vote for the one that feels better; votes make 60 % of the final ranking, the grader 40 %."></a>
</p>

<h3 align="center">
  <a href="https://dominikkozak.github.io/FPS-AnimBench/#vote">Vote</a> ·
  <a href="https://dominikkozak.github.io/FPS-AnimBench/">Results</a> ·
  <a href="docs/METHODOLOGY.md">Method</a> ·
  <a href="CONTRIBUTING.md">Add your model</a>
</h3>

## How it works

1. **An AI agent gets a pistol, two hands and a text brief.** It has 60 minutes in Blender and no internet.
2. **A grader measures every frame.** Does the hand hold the weapon? Does anything clip? It runs offline and always gives the same score.
3. **People vote without seeing the names.** Millimeters can't tell you how a move feels, so votes make 60 % of the final ranking and the grader 40 %.

| Task | What the AI has to animate |
|---|---|
| T1 Ready up | Finger out of the guard, pistol up into a two-handed grip |
| T2 Controlled pair | Two shots with recoil, back on target in between |
| T3 Aimed shot | Aim down the sights, one shot, sights back on target |
| T4 Tap and rack | Slap the magazine in, rack the slide |
| T5 Empty reload | Magazine out, fresh one in, slide released |
| T6 to T8 | Private, so that no model can be trained for them. Only the scores are public |

## Run it on your model

You need [Docker](https://www.docker.com/), [uv](https://docs.astral.sh/uv/) and an API key of your model in a file called `.env`, for example `ANTHROPIC_API_KEY=...`.

```bash
git clone https://github.com/DominikKozak/FPS-AnimBench && cd FPS-AnimBench
uv tool install harbor==0.30.0

harbor run -p tasks/t5_empty_reload -a claude-code -m anthropic/claude-opus-5-6 --effort high \
  --ak skip_install=true --ak disable_web_search=true --allow-agent-host api.anthropic.com \
  --extra-docker-compose environment/docker-compose.dev-agents.yaml --env-file .env
```

This is one attempt at one task and it uses your paid API credit. The first start also builds a Docker image with Blender.
The score, an X-ray video and a 3D file land in `jobs/<run>/<task>/verifier/`. Use `-p tasks` for all five public tasks.
Happy with it? [Send it in](CONTRIBUTING.md#add-your-model).

## Good to know

- **Status:** v0.2, December 2026. The first pilot, v0.1, is archived on the site; scores of the two versions must not be compared.
- **Conflict of interest:** Claude Opus 5.6 helped to build the benchmark and is also ranked in it. [What we did about it and other limits](docs/METHODOLOGY.md#6-limits-of-this-version)
- **Want to change something?** [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) shows where everything is.

## License

| What | License |
|---|---|
| Code and documentation | [MIT](LICENSE) |
| Hands, pistol, scenes and animations of v0.2 (`.blend`, `.glb`, videos and pictures of them) | [CC BY 4.0](LICENSE-ASSETS): use them for anything, also commercially, and credit **"Dominik Kozak, FPS-AnimBench"** with a link to this page |
| Animations of v0.1 (`demo_viewer/v0.1/`) and the sounds in `brand/clip/sounds/`, `brand/game-sounds/` and `demo_viewer/sounds/` | [CC0](https://creativecommons.org/publicdomain/zero/1.0/) |

Company logos in `demo_viewer/icons/` belong to their owners and are not covered by these licenses.
