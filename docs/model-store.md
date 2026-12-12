# Model Store overlay

Create `~/.config/tiinyos/model-store.json` and restart TiinyOS. If you set
`XDG_CONFIG_HOME`, use its `tiinyos` subdirectory instead. To try a separate
file without changing your defaults, launch with
`TIINY_MODEL_STORE="$PWD/catalog.json" tiinyos`.

```json
{
  "models": [
    {
      "id": "local/demo",
      "name": "Local demo",
      "type": "Custom",
      "description": "A reference card for our internal catalog.",
      "context_window": 8192,
      "input": "Text",
      "output": "Text",
      "capabilities": ["tools"]
    }
  ],
  "overrides": [
    {
      "id": "existing-group-id",
      "name": "Team favorite",
      "description": "Use this configuration for short tasks."
    }
  ]
}
```

- **Add a card** with a unique `id`, a `name` and a `type`. The desktop adds
  the type to its filters. Existing device identities and variant IDs win
  collisions. Use a distinct prefix such as `local/`.
- **Edit a listing** by matching the exact group `id` in the device's
  `/api/v1/models/online_models` response. Omitted fields stay unchanged.
  Unknown IDs are ignored. Only the original device variants can be downloaded.
- **Share definitions** by editing [linux/model-store.json](../linux/model-store.json)
  before building. Personal entries replace bundled entries with the same
  ID in the same section. Remove the personal file and restart to revert.

Optional text fields include `description`, `model_task`, `params`, `size`,
`version_label`, `input`, `output`, `context`, `image_size` and `hf_repo_id`.
Use a positive integer or text for `context_window`. The `supported` and
`capabilities` arrays accept up to 32 strings each.

The overlay applies to successful Store directory reads. A new card describes
a model. To run it, import a supported model on the device or use a device
catalog entry. The overlay cannot supply download targets, set installed
state, change online API responses or grant access to a workspace.

Each file can contain up to 256 entries per section and 1 MiB of JSON.
Invalid files are skipped with a warning. From the repository root, validate
a file with Node before restarting.

```sh
node -e 'require("./linux/model-store.js").read(process.argv[1])' "$PWD/catalog.json"
```
