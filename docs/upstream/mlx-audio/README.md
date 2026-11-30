# MLX-Audio option compatibility

Upstream [MLX-Audio](https://github.com/Blaizzy/mlx-audio), MIT, pinned at
`22f7ae49fdc95ef93bf2103a8a77cdf3d40012c2`. The local Hapa Drama wrapper can pass `--seed` and
`--text_encoder_model` for adapted models. This patch captures the two
CLI declarations from the existing local runtime. Source replay matches the
current local file. Model behavior and determinism remain unverified.

From a clean upstream checkout at that exact revision, inspect the patch and
run `git apply --check /path/to/cli-options.patch` before applying it.
The Hapa source repository keeps the patch and [original license](LICENSE).
Runtime environments, model weights and generated media stay local.
