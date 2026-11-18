---
sidebar_position: 1.5
sidebar_label: "Distributed Training"
last_verified: 2026-11-18
---

# Distributed Training with LightningTrainer

This guide is for ML engineers and data scientists who have already trained a model with the SDK and now need to scale it across multiple workers or GPUs — by the end, you'll know exactly which `LightningTrainerParam` knob to reach for, whether that's picking a distributed strategy, warm-starting from existing weights, or recovering an interrupted run. If you haven't run a training task yet, start with the [Model Training Guide](./train-and-register-a-model.md) — this page picks up where its Lightning section leaves off.

Tasks can also run on Spark instead of Ray. See [Spark Tasks](../ml-pipelines/spark-tasks.md) for when to choose which.

`LightningTrainer` is Michelangelo AI's trainer SDK for running a PyTorch Lightning training loop across a Ray cluster. It is a subclass of Ray's `TorchTrainer` that handles worker setup, dataset sharding, distributed strategy wiring, and checkpointing, so your code only supplies a `LightningModule` factory and two Ray Datasets.

## What you'll learn

* How `RayTask`, `ScalingConfig`, and `LightningTrainerParam` divide responsibility for a distributed run
* Every `LightningTrainerParam` field, and the Lightning defaults the trainer changes out from under you
* How to pick between DDP, FSDP, FSDP2, and DeepSpeed
* How to load trained weights back into a plain `torch.nn.Module`
* How to warm-start from existing weights and auto-resume an interrupted run
* How to observe a run with loggers, observers, and profiler sinks

## Prerequisites

- **A prepared dataset** — training and validation data as Ray Datasets. See [Data Preparation](../getting-started/prepare-your-data.md).
- **The trainer extra installed** — `cd python && poetry install -E trainer` from the repo root. Some features need additional extras: `trainer-deepspeed` for the DeepSpeed strategy, and `trainer-mlflow` or `trainer-comet` for the matching profiler sinks.
- **A running sandbox** for remote runs. See [Sandbox Setup](../../getting-started/sandbox-setup.md).
- **Ray 2.55 or newer in your task image** if your platform has Ray log persistence enabled. The KubeRay `collector` sidecar that ships Ray logs to object storage defaults to the `"ALL"` event-type filter, which Ray rejects before 2.54; the v1.7 collector targets Ray 2.55. On an older Ray image the sidecar still collects file logs, but Ray event export does not work, so the History Server replay is incomplete — no task, actor, or job event timeline. Ask your platform operator to set `logPersistence.exposableEventTypes` to the explicit event list instead.

## How the pieces fit together

Three layers of configuration control a distributed run, and they are easy to confuse:

| Layer | Type | Controls |
| --- | --- | --- |
| `RayTask` | `@uniflow.task(config=...)` | The **Ray cluster** the task runs on — head/worker pod sizes and count |
| `ScalingConfig` | `ray.train.ScalingConfig` | The **Ray Train workers** scheduled onto that cluster — how many training processes, and their per-worker resources |
| `LightningTrainerParam` | `michelangelo.lib.trainer.torch.pytorch_lightning` | The **training run itself** — model factory, data, batch size, Lightning arguments |

`RayTask` provisions the cluster; `ScalingConfig` requests a slice of it for training. If `ScalingConfig` asks for more workers or resources than `RayTask` provisioned, training will hang waiting for resources that never arrive.

:::warning
`ScalingConfig(num_workers=N)` must fit inside the cluster `RayTask` creates. A `RayTask(worker_instances=4, worker_cpu=4)` cluster cannot satisfy `ScalingConfig(num_workers=8, resources_per_worker={"CPU": 4})`.
:::

## A minimal training task

```python
import michelangelo.uniflow.core as uniflow
from michelangelo.lib.trainer.torch.pytorch_lightning import (
    LightningTrainer,
    LightningTrainerParam,
)
from michelangelo.uniflow.plugins.ray import RayTask, create_run_config
from michelangelo.workflow.variables import DatasetVariable
from ray.train import CheckpointConfig, ScalingConfig


def create_model(hidden_dim: int, learning_rate: float):
    """Runs on each worker — returns a pytorch_lightning.LightningModule."""
    from my_project.models import MyLightningModule

    return MyLightningModule(hidden_dim=hidden_dim, learning_rate=learning_rate)


@uniflow.task(
    config=RayTask(
        head_cpu=2,
        head_memory="8Gi",
        worker_cpu=4,
        worker_memory="16Gi",
        worker_instances=4,
    )
)
def train(train_dv: DatasetVariable, val_dv: DatasetVariable):
    train_dv.load_ray_dataset()
    val_dv.load_ray_dataset()

    trainer = LightningTrainer(
        trainer_param=LightningTrainerParam(
            create_model_fn=create_model,
            create_model_fn_kwargs={"hidden_dim": 256, "learning_rate": 1e-4},
            train_data=train_dv.value,
            val_data=val_dv.value,
            batch_size=32,
            lightning_trainer_kwargs={
                "max_epochs": 5,
                "precision": "16-mixed",
                "log_every_n_steps": 10,
            },
        ),
        run_config=create_run_config(
            name="my-training-run",
            checkpoint_config=CheckpointConfig(
                num_to_keep=1,
                checkpoint_score_attribute="val_loss",
                checkpoint_score_order="min",
            ),
        ),
        scaling_config=ScalingConfig(
            num_workers=4,
            use_gpu=True,
            resources_per_worker={"CPU": 4},
        ),
    )

    result = trainer.train()
    return result["checkpoint_path"]
```

`train()` returns a dict with three keys:

| Key | Description |
| --- | --- |
| `checkpoint_path` | Path to the latest checkpoint |
| `path` | The Ray result path for the run |
| `metrics` | Final metrics reported by the run |

:::note
`create_model_fn` is invoked **on each worker** as `create_model_fn(**create_model_fn_kwargs)`. The model is never pickled across process boundaries, so import heavy model dependencies inside the factory rather than at module scope.
:::

## LightningTrainerParam reference

**Required:**

| Parameter | Type | Description |
| --- | --- | --- |
| `create_model_fn` | `Callable` | Factory returning a `LightningModule`, called on each worker |
| `create_model_fn_kwargs` | `dict` | Keyword arguments passed to the factory |
| `train_data` | `ray.data.Dataset` | Training dataset¹ |
| `val_data` | `ray.data.Dataset` | Validation dataset¹ |

¹ Both are typed `ray.data.Dataset | None`. They can be `None` only with a file-backed `custom_dataloader` (`CustomDataloaderParam(file_backed=True)`); otherwise construction raises `UserInputError`. See [Custom dataloaders](#custom-dataloaders).

**Optional:**

| Parameter | Default | Description |
| --- | --- | --- |
| `batch_size` | `8` | Per-worker training batch size |
| `num_shuffle_batches` | `10` | Batches held in the Ray Data local shuffle buffer. `0` disables shuffling |
| `prefetch_batches` | `1` | Batches Ray Data fetches, formats and collates ahead of the training step (train and validation). Raise it for input-bound training; `0` disables prefetching |
| `upload_async` | `False` | Upload the epoch-end checkpoint in the background via Ray Train's native async upload instead of blocking training. Needs a Ray version with `ray.train.CheckpointUploadMode`; otherwise a warning is logged and the upload stays synchronous. Ignored with per-node (model-parallel) checkpointing |
| `val_batch_size` | `None` | Per-worker validation batch size. `None` reuses `batch_size`. Validation holds no gradients or optimizer state, so it can often use a larger value |
| `num_epochs` | `1` | Deprecated — use `lightning_trainer_kwargs={"max_epochs": N}` instead; see warning below |
| `data_collate_fn` | `None` | Custom collate function; defaults to Ray Data's column-tensor output |
| `lightning_trainer_kwargs` | `{}` | Forwarded to `pytorch_lightning.Trainer(...)` — see below |
| `initial_weights_path` | `None` | State dict to warm-start from (local, `s3://`, `gs://`, …) |
| `transfer_learning_spec` | `None` | Freeze layers after construction — see [Warm starts](#warm-starts). Only the freeze half is implemented in OSS today |
| `incremental_training_spec` | `None` | Not implemented in OSS today — see [Warm starts](#warm-starts) |
| `training_observer` | `None` | Callbacks for training events — see [Observing a run](#observing-a-run) |
| `experiment_store` | `None` | Enables opt-in auto-resume — see [Auto-resume](#auto-resume-across-runs) |
| `profiler_sink` | `None` | Ships profiler output to an experiment tracker |
| `custom_dataloader` | `None` | Replaces the Ray Data dataloaders with your own factory — see [Custom dataloaders](#custom-dataloaders) |
| `drop_last` | `False` | Drop the last incomplete training batch of each epoch (validation unaffected). With a fractional `limit_train_batches`, the fraction is applied to the count of full batches |
| `random_seed` | `None` | Seeds each worker with `pytorch_lightning.seed_everything`; an integer in `0..2**32 - 1` |

`random_seed` calls `pytorch_lightning.seed_everything(random_seed, workers=True)` on every worker before the dataloaders and model are created, so weight initialisation and dropout are seeded. Every worker uses the same seed, so dropout masks are the same on different data shards. `workers=True` also seeds torch `DataLoader` workers in a `custom_dataloader`; Ray Data batches are unaffected. It does not control shuffle order or non-deterministic CUDA kernels. A future shuffle seed should be derived from this field rather than added as another option. Out-of-range values, booleans and non-integers are rejected.

:::warning
`num_epochs` is deprecated and logs a warning when set. Use `lightning_trainer_kwargs={"max_epochs": N}` instead.
:::

### Defaults that differ from Lightning

The trainer applies three defaults before constructing `pytorch_lightning.Trainer`. Each is a normal `lightning_trainer_kwargs` key you can override:

| Key | Trainer default | Lightning default |
| --- | --- | --- |
| `max_epochs` | `1` | `None`, which Lightning resolves to 1000 |
| `num_sanity_val_steps` | `0` | `2` |
| `enable_progress_bar` | `False` | `True` |

:::warning
`max_epochs` defaults to **1**, not Lightning's usual 1000. A run that looks like it stopped early after one epoch is almost always this default rather than a bug — set `lightning_trainer_kwargs={"max_epochs": N}` explicitly.
:::

`enable_checkpointing` is the exception — it is **derived** from whether a `ModelCheckpoint` callback is present, and setting it directly in `lightning_trainer_kwargs` is ignored with a warning.

## Custom dataloaders

By default each worker iterates its Ray Data shard with `iter_torch_batches`. To build batches yourself, for example to use a file format Ray Data can't read or an existing PyTorch dataloader, supply a dataloader factory. There are two ways to configure it, depending on which layer you use.

### Library level: `CustomDataloaderParam`

When you construct `LightningTrainerParam` yourself, set `custom_dataloader` to a `CustomDataloaderParam`. It's defined in `michelangelo.lib.trainer.torch.pytorch_lightning.schema`.

| Field | Default | Description |
| --- | --- | --- |
| `factory` | required | A `DataLoaderFactory` callable (see below). It's resolved on the driver and shipped to workers, so it must be picklable |
| `train_dataset_path` | required | Path or URI passed to the factory for the `"train"` stage |
| `validation_dataset_path` | required | Path or URI passed to the factory for the `"validation"` stage |
| `factory_kwargs` | `{}` | Extra keyword arguments forwarded to every factory call |
| `read_kwargs` | `{}` | Read settings, such as `{"columns": [...]}`, forwarded to the factory |
| `file_backed` | `False` | `True` means the factory reads files itself and no Ray Dataset is shipped to workers |

The factory follows the `DataLoaderFactory` protocol from the same module. It runs once per stage on every worker, and the iterable it returns becomes Lightning's dataloader for that stage:

```python
def __call__(
    self,
    stage: str,                   # "train" or "validation"
    *,
    dataset_path: str,
    read_kwargs: dict[str, Any],
    **kwargs: Any,                # factory_kwargs, plus ds in Ray-backed mode
) -> Iterable[Any]: ...
```

The two modes differ in what the factory receives:

- **Ray-backed** (`file_backed=False`): the factory also gets `ds=`, the worker's shard of `train_data` or `val_data`. Ray has already split it across workers.
- **File-backed** (`file_backed=True`): there's no `ds`. The factory reads `dataset_path` itself and **must shard by worker**, for example with `ray.train.get_context().get_world_rank()` and `get_world_size()`. In this mode `train_data` and `val_data` may be `None`.

Declare `ds=None`, or accept `**kwargs`, and the same factory works in both modes:

```python
from michelangelo.lib.trainer.torch.pytorch_lightning.schema import CustomDataloaderParam


def build_loader(stage, *, dataset_path, read_kwargs, batch_size=32, ds=None):
    if ds is not None:
        return ds.iter_torch_batches(batch_size=batch_size)
    return MyFileDataLoader(dataset_path, columns=read_kwargs.get("columns"))  # your own loader


custom_dataloader = CustomDataloaderParam(
    factory=build_loader,
    train_dataset_path="s3://my-bucket/train/",
    validation_dataset_path="s3://my-bucket/val/",
    factory_kwargs={"batch_size": 64},
    file_backed=True,
)
```

The factory owns batching, so with a custom dataloader these settings are **not applied**:

- `batch_size`, `num_shuffle_batches` and `data_collate_fn`;
- the Ray Dataset capping done for `limit_*_batches`. Lightning still honours integer `limit_*_batches` values itself.

A factory that returns `None` for a stage raises `UserInputError`.

### Workflow level: `CustomDataloaderConfig`

The tabular trainer task configures the same feature through `CustomDataloaderConfig`, which is in `michelangelo.workflow.schema.custom_dataloader`. It uses different field names, because it refers to the factory by import path instead of holding the function:

| Field | Default | Description |
| --- | --- | --- |
| `build_dataloader_fn` | required | **Dotted import path** to the factory, e.g. `"my_project.data.build_loader"` |
| `build_dataloader_kwargs` | `{}` | Extra keyword arguments forwarded to the factory |
| `sample_data_fn` | `None` | Optional dotted path to a function that builds the model's `sample_data` on the driver. When unset, sample data comes from the first train batch |
| `sample_data_fn_kwargs` | `{}` | Extra keyword arguments for `sample_data_fn` |
| `kind` | `CustomDataloaderKind.RAY_DATA` | `RAY_DATA` or `FILE_BACKED`, matching the two modes above |

Set it through `LightningTrainerConfig(dataloading_config=DataloadingConfig(custom_dataloader_config=...))`. Both classes are importable from `michelangelo.workflow.schema.tabular_trainer`. Combining it with `parquet_read_config` or `batch_iter_config` raises `ConfigurationError`, because those settings would be ignored. Each batch the factory yields must be a `dict` mapping column names to batched tensors. For worked configurations, see `python/michelangelo/workflow/tasks/tabular_trainer/tests/custom_dataloader_test.py`.

## Choosing a distributed strategy

Pass `strategy` inside `lightning_trainer_kwargs`, as either a string or a Lightning `Strategy` instance. Strings resolve to Ray-aware implementations:

| `strategy` | Resolves to | Use when |
| --- | --- | --- |
| `None` or `"ddp"` | `RayDDPStrategy` | The model fits on one device; the default |
| `"fsdp"` | `RayFSDPStrategy` | The model is too large for one device |
| `"fsdp2"` | `RayModelParallelStrategy` | As above, on PyTorch Lightning 2.3+ |
| `"deepspeed"` | `RayDeepSpeedStrategy` | You want ZeRO optimizer/gradient sharding (needs the `trainer-deepspeed` extra) |

Anything else raises a `ValueError`. Strategy constructor arguments go in a sibling `strategy_kwargs` dict:

```python
lightning_trainer_kwargs={
    "strategy": "fsdp",
    "strategy_kwargs": {"sharding_strategy": "SHARD_GRAD_OP"},
    "precision": "16-mixed",
}
```

### FSDP2 constraints

`RayModelParallelStrategy` (`"fsdp2"`) fills a gap — Ray Train ships no `ModelParallelStrategy` equivalent — and deliberately rejects settings that Ray Train already owns. These `strategy_kwargs` raise `ValueError`:

- `tensor_parallel_size` — tensor parallelism is not currently supported
- `data_parallel_size` — FSDP2 always shards across the full world size
- `process_group_backend` and `timeout` — set by Ray Train

`save_distributed_checkpoint=False` is also unsupported; FSDP2 always writes sharded checkpoints and the trainer forces it back to `True` with a warning.

## Loading trained weights into a model

`train()` gives you a checkpoint path, but checkpoint *format* varies by strategy: DDP writes a single file, DeepSpeed writes a sharded ZeRO directory, and FSDP2 writes a distributed checkpoint. `LightningTrainerWithStateDict` absorbs that difference:

```python
from michelangelo.lib.trainer.torch.pytorch_lightning import LightningTrainerWithStateDict

trainer = LightningTrainerWithStateDict(
    trainer_param=trainer_param,
    run_config=run_config,
    scaling_config=scaling_config,
)
trainer.train()

model = MyTorchModel()
trainer.update_model_state_dict(model)  # populated in place
```

The method reads the strategy off `lightning_trainer_kwargs` and picks the right loader — including converting a DeepSpeed ZeRO checkpoint to an fp32 state dict. It raises `ValueError` if called before `train()`.

:::note
Weights load with `strict=False`, so a checkpoint that does not cover every layer in your model will silently leave the remainder at their initialized values.
:::

## Warm starts

Two mechanisms start a run from existing weights.

**`initial_weights_path`** — the simplest, and the only one that actually loads a baseline model's weights today. Rank 0 downloads the state dict and broadcasts it to the other workers:

```python
LightningTrainerParam(..., initial_weights_path="s3://my-bucket/baseline/model.pt")
```

**`TransferLearningSpec`** — freezes layers after `create_model_fn` returns:

```python
from michelangelo.lib.trainer.torch.pytorch_lightning import (
    LearningMode,
    ModelSpec,
    TransferLearningSpec,
)
from michelangelo.lib.trainer.torch.pytorch_lightning.schema import TransferLearningMetadata

spec = TransferLearningSpec(
    metadata=TransferLearningMetadata(
        learning_mode=LearningMode.TRANSFER_LEARNING,
        baseline_model=ModelSpec(project_name="my-project", model_name="base-encoder"),
    ),
    layer_names_to_freeze_regex=[r"^encoder\.embeddings\..*"],
)
```

:::warning
Only the freeze half of `TransferLearningSpec` is implemented in OSS today. `layer_names_to_freeze` and `layer_names_to_freeze_regex` are read by the trainer and applied after `create_model_fn` returns. The inherit-from-baseline half — `metadata.baseline_model`, `model_loader_function`, and `layer_names_to_inherit` / `layer_names_to_inherit_regex` — is schema-only: nothing in the training loop reads it, so setting it does not load or copy any layers. `ModelSpec` (`project_name`, `model_name`, `revision_id`) mirrors how a model is identified once it's in the [Model Registry](./model-registry-guide.md), but that identity isn't wired to anything here yet.

To combine warm-starting with freezing today, load the full baseline state dict yourself via `initial_weights_path`, then use `layer_names_to_freeze` / `layer_names_to_freeze_regex` to freeze the subset you don't want to keep training.
:::

**`IncrementalTrainingSpec`** — not implemented in OSS today. `incremental_training_spec`, `load_optimizer_weights`, and `override_incremental_training_epoch` are accepted by `LightningTrainerParam`, but the training loop never reads them, so setting `incremental_training_spec` has no effect on a run. Leave it unset until this ships.

:::info
Both specs also carry a `fused_model_submodule` field. It is reserved for future use and has no effect today — nothing currently reads it. Leave it unset.
:::

## Auto-resume across runs

Ray Train V2 resumes natively when a run reuses its `storage_path/name` directory. An `ExperimentStore` adds a pluggable fallback for when Ray's native checkpoint state is unavailable:

```python
from michelangelo.lib.trainer.torch.pytorch_lightning import FsspecExperimentStore

trainer = LightningTrainer(
    trainer_param=LightningTrainerParam(..., experiment_store=FsspecExperimentStore()),
    run_config=create_run_config(name="my-training-run", storage_path="s3://my-bucket/runs"),
    scaling_config=scaling_config,
)
```

The store records this run's experiment directory on rank 0, keyed by `(storage_path, run_name)`. A later run with the same identity resolves that directory and seeds from its latest checkpoint — but only if Ray has no native checkpoint to restore, which always takes priority.

Auto-resume is skipped when `RunConfig` lacks either `name` or `storage_path` — the run proceeds normally and the reason is recorded in the logs at `INFO` level, so check there if a resume you expected did not happen. Neither store method may raise; a failed lookup means "nothing to resume" rather than a failed run.

:::warning
Auto-resume resolves at **construction** time, because Ray Train V2 freezes the run context when the trainer is built. Passing `run_config` to `train()` overrides the config but will not re-trigger resumption — pass it to the constructor instead. The trainer logs a warning if you do this with a store configured.
:::

To use a different backend, implement the `ExperimentStore` protocol's `track()` and `locate_resumable()` methods. Implementations must be picklable, since Ray serializes the store to workers.

## Observing a run

**Loggers** pass through `lightning_trainer_kwargs`, with an optional `logger_kwargs` sibling:

```python
from pytorch_lightning.loggers import MLFlowLogger

lightning_trainer_kwargs={"logger": MLFlowLogger(experiment_name="my-experiment")}
```

**`TrainingObserver`** receives structured events. Implement two methods:

```python
class MyObserver:
    def on_result(self, metrics: dict, checkpoint_path: str | None) -> None:
        """Called once on the driver after training completes."""

    def on_checkpoint_saved(
        self, epoch: int, step: int, metrics: dict, checkpoint_path: str
    ) -> None:
        """Called on every worker each time a checkpoint is saved."""
```

:::warning
`on_checkpoint_saved` fires on **all** ranks, not just rank 0. Guard on rank internally or make the implementation idempotent, or side effects like DB writes will be duplicated across workers. The observer must also be picklable.
:::

**`profiler_sink`** ships PyTorch profiler output to a tracker after `fit()` returns, on each node-local rank 0. Two implementations ship with the SDK:

```python
from michelangelo.lib.trainer.torch.pytorch_lightning import (
    comet_profiler_sink,
    mlflow_profiler_sink,
)

LightningTrainerParam(..., profiler_sink=mlflow_profiler_sink)
```

The sink is skipped when no profiler is configured or when the profiler config sets `upload_profiler_results: False`; exceptions it raises are logged and swallowed rather than failing the run.

:::warning
`comet_profiler_sink` and `mlflow_profiler_sink` read the Lightning logger's `.experiment` property, which Lightning restricts to **global** rank 0 — on every other worker it silently returns a no-op dummy object and the upload is dropped. In a multi-node run, only the node holding global rank 0 actually exports its profile; the other nodes' `profiler_logs` directories are written but never shipped. Pass a custom sink built on a directly-constructed client if you need per-node profiles.
:::

## Troubleshooting

| Symptom | Likely cause |
| --- | --- |
| Training hangs before the first epoch | `ScalingConfig` requests more resources than `RayTask` provisioned |
| `ValueError` on an FSDP2 `strategy_kwargs` key | Setting a parallelism or process-group option Ray Train owns — see [FSDP2 constraints](#fsdp2-constraints) |
| Out of memory | Lower `batch_size`, raise `worker_memory`, or switch to `"fsdp"` / `"deepspeed"` |
| Loaded model has untrained layers | `update_model_state_dict` uses `strict=False`; check that the checkpoint's layer names match |
| Resume did not happen | `RunConfig` is missing `name` or `storage_path`, or `run_config` was passed to `train()` instead of the constructor |
| Duplicate side effects per epoch | `on_checkpoint_saved` runs on every worker |

## What's next?

- [**Model Registry**](./model-registry-guide.md) — version and store the trained model
- [**Deploy a Model**](./deploy-a-model.md) — serve it for inference
- [**Examples**](../examples/index.md) — working distributed runs, including GPT fine-tuning with LoRA and [Nomic embedding training](https://github.com/michelangelo-ai/michelangelo-examples/tree/main/src/michelangelo_examples/nomic_ai/pipelines/train)
- [**Python SDK Reference**](../../api-reference/python-sdk/index.md) — generated signatures for the wider SDK surface (tasks, workflows, plugins); `LightningTrainer` itself isn't in the generated reference yet
