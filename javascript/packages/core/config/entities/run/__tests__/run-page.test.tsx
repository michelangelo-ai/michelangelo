import { render, screen } from '@testing-library/react';

import { PipelineRunState, PipelineRunStepState } from '#core/config/entities/run/types';
import { TRAIN_PHASE } from '#core/config/phases/train';
import { EntityDetailRoute } from '#core/router/entity-detail-route';
import { buildWrapper } from '#core/test/wrappers/build-wrapper';
import { getErrorProviderWrapper } from '#core/test/wrappers/get-error-provider-wrapper';
import { getRouterWrapper } from '#core/test/wrappers/get-router-wrapper';
import {
  createQueryMockRouter,
  getServiceProviderWrapper,
} from '#core/test/wrappers/get-service-provider-wrapper';

describe('Run detail page', () => {
  describe('information tab', () => {
    const buildRun = (overrides: Record<string, unknown> = {}) => ({
      metadata: {
        name: 'run-1',
        creationTimestamp: '2023-11-14T22:13:20Z',
        labels: { 'michelangelo/environment': 'development' },
      },
      spec: {
        actor: { name: 'jsmith' },
        pipeline: { name: 'prediction-pipeline' },
      },
      status: {
        state: PipelineRunState.SUCCEEDED,
        steps: [
          {
            name: 'Execute Workflow',
            displayName: 'Execute Workflow',
            state: PipelineRunStepState.SUCCEEDED,
            startTime: '2023-11-14T22:13:30Z',
            endTime: '2023-11-14T23:06:26Z',
            logUrl: 'https://workflow.example.com/run-1',
          },
        ],
      },
      ...overrides,
    });

    it('renders the workflow log link, status indicators, and environment', async () => {
      render(
        <EntityDetailRoute phases={{ train: TRAIN_PHASE }} />,
        buildWrapper([
          getErrorProviderWrapper(),
          getRouterWrapper({
            location: '/myproject/train/runs/run-1/information',
          }),
          getServiceProviderWrapper({
            request: createQueryMockRouter({ GetPipelineRun: { pipelineRun: buildRun() } }),
          }),
        ])
      );

      const logLink = await screen.findByRole('link', { name: 'Michelangelo pipeline run logs' });
      expect(logLink).toHaveAttribute('href', 'https://workflow.example.com/run-1');

      // 1700003186 - 1700000000 = 3186s = 53 minutes 6 seconds
      expect(screen.getByLabelText('Duration')).toHaveValue('53 minutes 6 seconds');
      const timestamp = screen.getByLabelText<HTMLInputElement>('Execution Timestamp');
      // Local-timezone rendering: fix the date, leave time-of-day and zone name open.
      expect(timestamp.value).toMatch(/^2023\/11\/1[45] \d{2}:\d{2}:\d{2} \(.+\)$/);
      expect(screen.getByLabelText('Environment')).toHaveValue('development');
      // Manual run: no parameter-id label, so the field renders empty.
      expect(screen.getByLabelText('Parameter ID')).toHaveValue('');
      // Successful run with no manifest snapshot or input: the conditional blocks stay hidden.
      expect(screen.queryByText('Message')).not.toBeInTheDocument();
      expect(screen.queryByText('Content')).not.toBeInTheDocument();
      expect(screen.queryByText('Input')).not.toBeInTheDocument();
    });

    it('shows the error message only for a run that failed with one', async () => {
      render(
        <EntityDetailRoute phases={{ train: TRAIN_PHASE }} />,
        buildWrapper([
          getErrorProviderWrapper(),
          getRouterWrapper({
            location: '/myproject/train/runs/run-1/information',
          }),
          getServiceProviderWrapper({
            request: createQueryMockRouter({
              GetPipelineRun: {
                pipelineRun: buildRun({
                  status: {
                    state: PipelineRunState.FAILED,
                    steps: [],
                    errorMessage: 'Task train failed:\nOOMKilled',
                  },
                }),
              },
            }),
          }),
        ])
      );

      expect(await screen.findByText('Message')).toBeInTheDocument();
      expect(screen.getByLabelText('Error message')).toHaveValue('Task train failed:\nOOMKilled');
    });

    it('prefers the scheduled execution timestamp label over creation time', async () => {
      render(
        <EntityDetailRoute phases={{ train: TRAIN_PHASE }} />,
        buildWrapper([
          getErrorProviderWrapper(),
          getRouterWrapper({
            location: '/myproject/train/runs/run-1/information',
          }),
          getServiceProviderWrapper({
            request: createQueryMockRouter({
              GetPipelineRun: {
                pipelineRun: buildRun({
                  metadata: {
                    name: 'run-1',
                    creationTimestamp: '2023-11-14T22:13:20Z',
                    labels: {
                      'michelangelo/environment': 'production',
                      // 2023-07-22T05:46:40Z — a backfill slot well before the object was created.
                      'pipelinerun.michelangelo/execution-timestamp': '1690004800',
                      'pipelinerun.michelangelo/parameter-id': 'daily-01',
                    },
                  },
                }),
              },
            }),
          }),
        ])
      );

      const timestamp = await screen.findByLabelText<HTMLInputElement>('Execution Timestamp');
      // Local-timezone rendering: fix the date, leave time-of-day and zone name open.
      expect(timestamp.value).toMatch(/^2023\/07\/2[12] \d{2}:\d{2}:\d{2} \(.+\)$/);
      expect(screen.getByLabelText('Parameter ID')).toHaveValue('daily-01');
    });

    it('renders the manifest content and run input as read-only JSON', async () => {
      render(
        <EntityDetailRoute phases={{ train: TRAIN_PHASE }} />,
        buildWrapper([
          getErrorProviderWrapper(),
          getRouterWrapper({
            location: '/myproject/train/runs/run-1/information',
          }),
          getServiceProviderWrapper({
            request: createQueryMockRouter({
              GetPipelineRun: {
                pipelineRun: buildRun({
                  spec: {
                    actor: { name: 'jsmith' },
                    pipeline: { name: 'prediction-pipeline' },
                    // Raw protobuf Struct, as the rpc layer delivers `spec.input`.
                    input: {
                      fields: {
                        learning_rate: { numberValue: 0.01 },
                        dataset: { stringValue: 'boston' },
                      },
                    },
                  },
                  status: {
                    state: PipelineRunState.SUCCEEDED,
                    steps: [],
                    sourcePipeline: {
                      pipeline: {
                        spec: {
                          manifest: {
                            type: 'PIPELINE_MANIFEST_TYPE_YAML',
                            content: {
                              typeUrl: 'type.googleapis.com/michelangelo.PredictionPipelineConf',
                              value: { meta: { workflow_version: 'v2' } },
                            },
                          },
                        },
                      },
                    },
                  },
                }),
              },
            }),
          }),
        ])
      );

      expect(await screen.findByText('Content')).toBeInTheDocument();
      expect(screen.getByText('Input')).toBeInTheDocument();
      // The CodeMirror editors render the pretty-printed JSON as page text.
      expect(document.body).toHaveTextContent('"workflow_version": "v2"');
      expect(document.body).toHaveTextContent('"learning_rate": 0.01');
      expect(document.body).toHaveTextContent('"dataset": "boston"');
    });

    it('links a resumed run back to its source run', async () => {
      render(
        <EntityDetailRoute phases={{ train: TRAIN_PHASE }} />,
        buildWrapper([
          getErrorProviderWrapper(),
          getRouterWrapper({
            location: '/myproject/train/runs/run-1/information',
          }),
          getServiceProviderWrapper({
            request: createQueryMockRouter({
              GetPipelineRun: {
                pipelineRun: buildRun({
                  spec: {
                    actor: { name: 'jsmith' },
                    pipeline: { name: 'prediction-pipeline' },
                    resume: { pipelineRun: { name: 'run-0', namespace: 'myproject' } },
                  },
                }),
              },
            }),
          }),
        ])
      );

      const resumeLink = await screen.findByRole('link', { name: 'Resumed from run-0' });
      expect(resumeLink).toHaveAttribute('href', '/myproject/train/runs/run-0');
    });

    it('omits the resume link and duration for a run that has not produced them', async () => {
      render(
        <EntityDetailRoute phases={{ train: TRAIN_PHASE }} />,
        buildWrapper([
          getErrorProviderWrapper(),
          getRouterWrapper({
            location: '/myproject/train/runs/run-1/information',
          }),
          getServiceProviderWrapper({
            request: createQueryMockRouter({
              GetPipelineRun: {
                pipelineRun: buildRun({ status: { state: PipelineRunState.PENDING, steps: [] } }),
              },
            }),
          }),
        ])
      );

      expect(await screen.findByLabelText('Duration')).toHaveValue('');
      expect(screen.queryByRole('link', { name: /Resumed from/ })).not.toBeInTheDocument();
    });
  });

  it('renders distinct Buildkite step cards and their log links', async () => {
    const firstUrl = 'https://buildkite.com/example/verify/builds/17';
    const secondUrl = 'https://buildkite.com/example/verify/builds/18';
    render(
      <EntityDetailRoute phases={{ train: TRAIN_PHASE }} />,
      buildWrapper([
        getErrorProviderWrapper(),
        getRouterWrapper({ location: '/myproject/train/runs/run-1/steps' }),
        getServiceProviderWrapper({
          request: createQueryMockRouter({
            GetPipelineRun: {
              pipelineRun: {
                metadata: { name: 'run-1' },
                status: {
                  state: PipelineRunState.SUCCEEDED,
                  steps: [
                    {
                      name: 'Execute Workflow',
                      state: PipelineRunStepState.SUCCEEDED,
                      subSteps: [
                        {
                          name: 'tasks/verify',
                          displayName: 'Verify',
                          state: PipelineRunStepState.SUCCEEDED,
                        },
                        {
                          name: 'buildkite-invoke-build/1',
                          displayName: 'Verify',
                          logUrl: firstUrl,
                          state: PipelineRunStepState.SUCCEEDED,
                        },
                        {
                          name: 'buildkite-invoke-build/2',
                          displayName: 'Verify (2)',
                          logUrl: secondUrl,
                          state: PipelineRunStepState.FAILED,
                          message: 'Buildkite build did not pass',
                        },
                      ],
                    },
                  ],
                },
              },
            },
          }),
        }),
      ])
    );

    const links = await screen.findAllByRole('link', { name: 'Click here' });
    expect(links.map((link) => link.getAttribute('href'))).toEqual([firstUrl, secondUrl]);
    const firstStep = document.getElementById('task-buildkite-invoke-build/1');
    const secondStep = document.getElementById('task-buildkite-invoke-build/2');
    expect(firstStep).toContainElement(links[0]);
    expect(secondStep).toContainElement(links[1]);
    expect(firstStep).toHaveTextContent('Verify');
    expect(secondStep).toHaveTextContent('Verify (2)');
    expect(secondStep).toHaveTextContent('Buildkite build did not pass');
  });
});
