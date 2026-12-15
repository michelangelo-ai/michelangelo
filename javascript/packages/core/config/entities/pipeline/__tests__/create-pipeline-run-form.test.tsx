import { useState } from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { vi } from 'vitest';

import { CreatePipelineRunForm } from '#core/config/entities/pipeline/create-pipeline-run-form';
import {
  NotificationEventType,
  NotificationResourceType,
  NotificationType,
  PipelineRunState,
  PipelineRunStepState,
} from '#core/config/entities/run/types';
import { buildWrapper } from '#core/test/wrappers/build-wrapper';
import { getBaseProviderWrapper } from '#core/test/wrappers/get-base-provider-wrapper';
import { getErrorProviderWrapper } from '#core/test/wrappers/get-error-provider-wrapper';
import { getIconProviderWrapper } from '#core/test/wrappers/get-icon-provider-wrapper';
import { getInterpolationProviderWrapper } from '#core/test/wrappers/get-interpolation-provider-wrapper';
import { getRouterWrapper } from '#core/test/wrappers/get-router-wrapper';
import {
  createQueryMockRouter,
  getServiceProviderWrapper,
} from '#core/test/wrappers/get-service-provider-wrapper';

import type { PipelineRun } from '#core/config/entities/run/types';

describe('CreatePipelineRunForm', () => {
  // Mount-when-visible pattern: the dispatcher mounts the component while open and
  // unmounts on close. This wrapper mirrors that — unmounting on onClose.
  function FormWrapper() {
    const [mounted, setMounted] = useState(true);
    const data = {
      metadata: { name: 'test-pipeline', namespace: 'test-namespace' },
      spec: { owner: { name: 'test-owner' } },
    };
    if (!mounted) return null;
    return <CreatePipelineRunForm record={data} onClose={() => setMounted(false)} />;
  }

  /** Environment is required, so every submit-path test must pick one first. */
  async function selectEnvironment(
    user: ReturnType<typeof userEvent.setup>,
    dialog: HTMLElement,
    label: 'Development' | 'Production'
  ) {
    await user.click(within(dialog).getByRole('radio', { name: label }));
  }

  it('submits pipeline run with correct data structure and closes dialog', async () => {
    const user = userEvent.setup();
    const mockResponse = { pipelineRun: { metadata: { name: 'created-run' } } };
    const mockRequest = createQueryMockRouter({
      ListRevision: { revisionList: { items: [] } },
      CreatePipelineRun: mockResponse,
    });

    render(
      <FormWrapper />,
      buildWrapper([
        getBaseProviderWrapper(),
        getIconProviderWrapper(),
        getErrorProviderWrapper(),
        getInterpolationProviderWrapper(),
        getRouterWrapper({ location: '/ma-dev-test/train/pipelines' }),
        getServiceProviderWrapper({ request: mockRequest }),
      ])
    );

    const dialog = await screen.findByRole('dialog', { name: 'Start new pipeline run' });
    await selectEnvironment(user, dialog, 'Development');
    const submitButton = within(dialog).getByRole('button', { name: 'Run' });
    await user.click(submitButton);

    await waitFor(() => {
      expect(mockRequest).toHaveBeenCalledWith(
        'CreatePipelineRun',
        expect.objectContaining({
          metadata: expect.objectContaining({
            name: expect.stringMatching(/^run-\d{8}-\d{6}-.+$/) as string,
            namespace: 'ma-dev-test',
            labels: { 'michelangelo/environment': 'development' },
          }) as Record<string, unknown>,
          spec: expect.objectContaining({
            pipeline: {
              name: 'test-pipeline',
              namespace: 'ma-dev-test',
            },
          }) as Record<string, unknown>,
        }),
        {}
      );
    });

    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
  });

  it('uses the run to the record when it is the Revision being viewed', async () => {
    const user = userEvent.setup();
    const mockRequest = createQueryMockRouter({
      ListRevision: { revisionList: { items: [] } },
      CreatePipelineRun: {},
    });
    const record = {
      metadata: { name: 'pipeline-test-pipeline-3f2a1b9c0d4e', namespace: 'ma-dev-test' },
      spec: {
        baseResource: { name: 'test-pipeline', namespace: 'ma-dev-test' },
        revisionId: '3f2a1b9c0d4e5f6a7b8c',
        owner: { name: 'test-owner' },
      },
    };

    render(
      <CreatePipelineRunForm record={record} onClose={vi.fn()} />,
      buildWrapper([
        getBaseProviderWrapper(),
        getIconProviderWrapper(),
        getErrorProviderWrapper(),
        getInterpolationProviderWrapper(),
        getRouterWrapper({ location: '/ma-dev-test/train/pipelines/test-pipeline/runs' }),
        getServiceProviderWrapper({ request: mockRequest }),
      ])
    );

    const dialog = await screen.findByRole('dialog', { name: 'Start new pipeline run' });
    expect(within(dialog).getByRole('textbox', { name: 'Revision ID' })).toHaveValue(
      'pipeline-test-pipeline-3f2a1b9c0d4e'
    );
    await selectEnvironment(user, dialog, 'Development');
    await user.click(within(dialog).getByRole('button', { name: 'Run' }));

    await waitFor(() => {
      expect(mockRequest).toHaveBeenCalledWith(
        'CreatePipelineRun',
        expect.objectContaining({
          spec: expect.objectContaining({
            pipeline: { name: 'test-pipeline', namespace: 'ma-dev-test' },
            revision: { name: 'pipeline-test-pipeline-3f2a1b9c0d4e', namespace: 'ma-dev-test' },
          }) as Record<string, unknown>,
        }),
        {}
      );
    });
  });

  it('uses the latest revision when the URL names none', async () => {
    const user = userEvent.setup();
    const mockRequest = createQueryMockRouter({
      ListRevision: { revisionList: { items: [] } },
      CreatePipelineRun: {},
    });
    const latestRevision = {
      name: 'pipeline-test-pipeline-9a8b7c6d5e4f',
      namespace: 'ma-dev-test',
    };
    const record = {
      metadata: { name: 'test-pipeline', namespace: 'ma-dev-test' },
      spec: { owner: { name: 'test-owner' } },
      status: { latestRevision },
    };

    render(
      <CreatePipelineRunForm record={record} onClose={vi.fn()} />,
      buildWrapper([
        getBaseProviderWrapper(),
        getIconProviderWrapper(),
        getErrorProviderWrapper(),
        getInterpolationProviderWrapper(),
        getRouterWrapper({ location: '/ma-dev-test/train/pipelines' }),
        getServiceProviderWrapper({ request: mockRequest }),
      ])
    );

    const dialog = await screen.findByRole('dialog', { name: 'Start new pipeline run' });
    expect(within(dialog).getByRole('textbox', { name: 'Revision ID' })).toHaveValue(
      latestRevision.name
    );
    await selectEnvironment(user, dialog, 'Development');
    await user.click(within(dialog).getByRole('button', { name: 'Run' }));

    await waitFor(() => {
      expect(mockRequest).toHaveBeenCalledWith(
        'CreatePipelineRun',
        expect.objectContaining({
          spec: expect.objectContaining({
            pipeline: { name: 'test-pipeline', namespace: 'ma-dev-test' },
            revision: latestRevision,
          }) as Record<string, unknown>,
        }),
        {}
      );
    });
  });

  it('leaves notifications empty when the toggle is left off', async () => {
    const user = userEvent.setup();
    const mockRequest = createQueryMockRouter({
      ListRevision: { revisionList: { items: [] } },
      CreatePipelineRun: {},
    });

    render(
      <FormWrapper />,
      buildWrapper([
        getBaseProviderWrapper(),
        getIconProviderWrapper(),
        getErrorProviderWrapper(),
        getInterpolationProviderWrapper(),
        getRouterWrapper({ location: '/ma-dev-test/train/pipelines' }),
        getServiceProviderWrapper({ request: mockRequest }),
      ])
    );

    const dialog = await screen.findByRole('dialog', { name: 'Start new pipeline run' });
    await selectEnvironment(user, dialog, 'Development');
    await user.click(within(dialog).getByRole('button', { name: 'Run' }));

    await waitFor(() => {
      expect(mockRequest).toHaveBeenCalledWith(
        'CreatePipelineRun',
        expect.objectContaining({
          spec: expect.objectContaining({ notifications: [] }) as Record<string, unknown>,
        }),
        {}
      );
    });
  });

  it('submits an email notification covering every event type once opted in', async () => {
    const user = userEvent.setup();
    const mockRequest = createQueryMockRouter({
      ListRevision: { revisionList: { items: [] } },
      CreatePipelineRun: {},
    });

    render(
      <FormWrapper />,
      buildWrapper([
        getBaseProviderWrapper(),
        getIconProviderWrapper(),
        getErrorProviderWrapper(),
        getInterpolationProviderWrapper(),
        getRouterWrapper({ location: '/ma-dev-test/train/pipelines' }),
        getServiceProviderWrapper({ request: mockRequest }),
      ])
    );

    const dialog = await screen.findByRole('dialog', { name: 'Start new pipeline run' });

    await user.click(
      within(dialog).getByRole('checkbox', {
        name: 'Do you want to receive notifications when pipeline run completed?',
      })
    );
    await user.type(
      within(dialog).getByPlaceholderText('e.g. name@example.com'),
      'oncall@example.com'
    );
    await selectEnvironment(user, dialog, 'Development');
    await user.click(within(dialog).getByRole('button', { name: 'Run' }));

    await waitFor(() => {
      expect(mockRequest).toHaveBeenCalledWith(
        'CreatePipelineRun',
        expect.objectContaining({
          spec: expect.objectContaining({
            notifications: [
              {
                notificationType: NotificationType.EMAIL,
                eventTypes: [
                  NotificationEventType.PIPELINE_RUN_STATE_STARTED,
                  NotificationEventType.PIPELINE_RUN_STATE_SUCCEEDED,
                  NotificationEventType.PIPELINE_RUN_STATE_FAILED,
                  NotificationEventType.PIPELINE_RUN_STATE_KILLED,
                  NotificationEventType.PIPELINE_RUN_STATE_SKIPPED,
                ],
                resourceType: NotificationResourceType.PIPELINE_RUN,
                emails: ['oncall@example.com'],
                slackDestinations: [],
              },
            ],
          }) as Record<string, unknown>,
        }),
        {}
      );
    });
  });

  it('submits both an email and a Slack notification when both are filled in', async () => {
    const user = userEvent.setup();
    const mockRequest = createQueryMockRouter({
      ListRevision: { revisionList: { items: [] } },
      CreatePipelineRun: {},
    });

    render(
      <FormWrapper />,
      buildWrapper([
        getBaseProviderWrapper(),
        getIconProviderWrapper(),
        getErrorProviderWrapper(),
        getInterpolationProviderWrapper(),
        getRouterWrapper({ location: '/ma-dev-test/train/pipelines' }),
        getServiceProviderWrapper({ request: mockRequest }),
      ])
    );

    const dialog = await screen.findByRole('dialog', { name: 'Start new pipeline run' });

    await user.click(
      within(dialog).getByRole('checkbox', {
        name: 'Do you want to receive notifications when pipeline run completed?',
      })
    );
    await user.type(
      within(dialog).getByPlaceholderText('e.g. name@example.com'),
      'oncall@example.com'
    );
    await user.type(within(dialog).getByPlaceholderText('e.g. #channel or @user'), '#ml-oncall');
    await selectEnvironment(user, dialog, 'Development');
    await user.click(within(dialog).getByRole('button', { name: 'Run' }));

    await waitFor(() => {
      expect(mockRequest).toHaveBeenCalledWith(
        'CreatePipelineRun',
        expect.objectContaining({
          spec: expect.objectContaining({
            notifications: [
              expect.objectContaining({
                notificationType: NotificationType.EMAIL,
                emails: ['oncall@example.com'],
              }) as Record<string, unknown>,
              expect.objectContaining({
                notificationType: NotificationType.SLACK,
                slackDestinations: ['#ml-oncall'],
              }) as Record<string, unknown>,
            ],
          }) as Record<string, unknown>,
        }),
        {}
      );
    });
  });

  it('omits a destination type left blank even when the toggle is on', async () => {
    const user = userEvent.setup();
    const mockRequest = createQueryMockRouter({
      ListRevision: { revisionList: { items: [] } },
      CreatePipelineRun: {},
    });

    render(
      <FormWrapper />,
      buildWrapper([
        getBaseProviderWrapper(),
        getIconProviderWrapper(),
        getErrorProviderWrapper(),
        getInterpolationProviderWrapper(),
        getRouterWrapper({ location: '/ma-dev-test/train/pipelines' }),
        getServiceProviderWrapper({ request: mockRequest }),
      ])
    );

    const dialog = await screen.findByRole('dialog', { name: 'Start new pipeline run' });

    await user.click(
      within(dialog).getByRole('checkbox', {
        name: 'Do you want to receive notifications when pipeline run completed?',
      })
    );
    await selectEnvironment(user, dialog, 'Development');
    await user.click(within(dialog).getByRole('button', { name: 'Run' }));

    await waitFor(() => {
      expect(mockRequest).toHaveBeenCalledWith(
        'CreatePipelineRun',
        expect.objectContaining({
          spec: expect.objectContaining({ notifications: [] }) as Record<string, unknown>,
        }),
        {}
      );
    });
  });

  it('keeps dialog open and displays error when submission fails', async () => {
    const user = userEvent.setup();
    const mockError = new Error('Test error');
    const mockRequest = createQueryMockRouter({
      ListRevision: { revisionList: { items: [] } },
      CreatePipelineRun: mockError,
    });

    render(
      <FormWrapper />,
      buildWrapper([
        getBaseProviderWrapper(),
        getIconProviderWrapper(),
        getErrorProviderWrapper(),
        getInterpolationProviderWrapper(),
        getRouterWrapper({ location: '/ma-dev-test/train/pipelines' }),
        getServiceProviderWrapper({ request: mockRequest }),
      ])
    );

    const dialog = await screen.findByRole('dialog');
    await selectEnvironment(user, dialog, 'Development');
    const submitButton = within(dialog).getByRole('button', { name: 'Run' });
    await user.click(submitButton);

    await screen.findByText(/Test error/);
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });

  it('includes description in payload when filled in', async () => {
    const user = userEvent.setup();
    const mockRequest = createQueryMockRouter({
      ListRevision: { revisionList: { items: [] } },
      CreatePipelineRun: {},
    });

    render(
      <FormWrapper />,
      buildWrapper([
        getBaseProviderWrapper(),
        getIconProviderWrapper(),
        getErrorProviderWrapper(),
        getInterpolationProviderWrapper(),
        getRouterWrapper({ location: '/ma-dev-test/train/pipelines' }),
        getServiceProviderWrapper({ request: mockRequest }),
      ])
    );

    const dialog = await screen.findByRole('dialog', { name: 'Start new pipeline run' });
    await user.type(
      screen.getByRole('textbox', { name: /description/i }),
      'nightly evaluation run'
    );
    await selectEnvironment(user, dialog, 'Development');
    await user.click(within(dialog).getByRole('button', { name: 'Run' }));

    await waitFor(() => {
      expect(mockRequest).toHaveBeenCalledWith(
        'CreatePipelineRun',
        expect.objectContaining({
          spec: expect.objectContaining({
            description: 'nightly evaluation run',
          }) as Record<string, unknown>,
        }),
        {}
      );
    });
  });

  it('renders both Development and Production environment options', async () => {
    render(
      <FormWrapper />,
      buildWrapper([
        getBaseProviderWrapper(),
        getIconProviderWrapper(),
        getErrorProviderWrapper(),
        getInterpolationProviderWrapper(),
        getRouterWrapper({ location: '/ma-dev-test/train/pipelines' }),
        getServiceProviderWrapper({
          request: createQueryMockRouter({
            ListRevision: { revisionList: { items: [] } },
            CreatePipelineRun: {},
          }),
        }),
      ])
    );

    const dialog = await screen.findByRole('dialog', { name: 'Start new pipeline run' });

    expect(within(dialog).getByRole('radio', { name: 'Development' })).toBeInTheDocument();
    expect(within(dialog).getByRole('radio', { name: 'Production' })).toBeInTheDocument();
  });

  it('defaults the Environment field to Development', async () => {
    render(
      <FormWrapper />,
      buildWrapper([
        getBaseProviderWrapper(),
        getIconProviderWrapper(),
        getErrorProviderWrapper(),
        getInterpolationProviderWrapper(),
        getRouterWrapper({ location: '/ma-dev-test/train/pipelines' }),
        getServiceProviderWrapper({
          request: createQueryMockRouter({
            ListRevision: { revisionList: { items: [] } },
            CreatePipelineRun: {},
          }),
        }),
      ])
    );

    const dialog = await screen.findByRole('dialog', { name: 'Start new pipeline run' });

    expect(within(dialog).getByRole('radio', { name: 'Development' })).toBeChecked();
    expect(within(dialog).getByRole('radio', { name: 'Production' })).not.toBeChecked();
  });

  it('submits the selected environment as a metadata label', async () => {
    const user = userEvent.setup();
    const mockRequest = createQueryMockRouter({
      ListRevision: { revisionList: { items: [] } },
      CreatePipelineRun: {},
    });

    render(
      <FormWrapper />,
      buildWrapper([
        getBaseProviderWrapper(),
        getIconProviderWrapper(),
        getErrorProviderWrapper(),
        getInterpolationProviderWrapper(),
        getRouterWrapper({ location: '/ma-dev-test/train/pipelines' }),
        getServiceProviderWrapper({ request: mockRequest }),
      ])
    );

    const dialog = await screen.findByRole('dialog', { name: 'Start new pipeline run' });
    await selectEnvironment(user, dialog, 'Production');
    await user.click(within(dialog).getByRole('button', { name: 'Run' }));

    await waitFor(() => {
      expect(mockRequest).toHaveBeenCalledWith(
        'CreatePipelineRun',
        expect.objectContaining({
          metadata: expect.objectContaining({
            labels: { 'michelangelo/environment': 'production' },
          }) as Record<string, unknown>,
        }),
        {}
      );
    });
  });

  describe('resuming a previous run', () => {
    const SOURCE_RUN = 'run-20260817-a3f9';

    /**
     * A finished run of `test-pipeline`, plus two runs the picker must exclude: one
     * belonging to a different pipeline, one still running.
     */
    const runListResponse = {
      pipelineRunList: {
        items: [
          {
            metadata: { name: SOURCE_RUN, creationTimestamp: '2025-08-17T14:13:20Z' },
            spec: { pipeline: { name: 'test-pipeline' } },
            status: { state: PipelineRunState.FAILED },
          },
          {
            metadata: { name: 'run-other-pipeline', creationTimestamp: '2025-08-17T17:00:00Z' },
            spec: { pipeline: { name: 'some-other-pipeline' } },
            status: { state: PipelineRunState.SUCCEEDED },
          },
          {
            metadata: { name: 'run-still-running', creationTimestamp: '2025-08-17T19:46:40Z' },
            spec: { pipeline: { name: 'test-pipeline' } },
            status: { state: PipelineRunState.RUNNING },
          },
        ],
      },
    };

    /**
     * Sub-steps of "Execute Workflow" are the DAG tasks. `name` holds the task path and
     * `displayName` the task name — only the latter is a valid `resumeFrom` value.
     */
    const sourceRunResponse = {
      pipelineRun: {
        metadata: { name: SOURCE_RUN },
        status: {
          steps: [
            {
              name: 'Image Build',
              displayName: 'Image Build',
              state: PipelineRunStepState.SUCCEEDED,
            },
            {
              name: 'Execute Workflow',
              displayName: 'Execute Workflow',
              state: PipelineRunStepState.FAILED,
              subSteps: [
                {
                  name: 'buildkite-invoke-build/1',
                  displayName: 'Verify Buildkite artifacts',
                  state: PipelineRunStepState.FAILED,
                },
                {
                  name: 'tasks/feature_gen',
                  displayName: 'feature_gen',
                  state: PipelineRunStepState.FAILED,
                  startTime: '2025-08-17T14:15:00Z',
                  endTime: '2025-08-17T14:24:12Z',
                },
                {
                  name: 'tasks/train_model',
                  displayName: 'train_model',
                  state: PipelineRunStepState.SKIPPED,
                },
              ],
            },
          ],
        },
      },
    };

    function renderForm(request: ReturnType<typeof createQueryMockRouter>) {
      return render(
        <FormWrapper />,
        buildWrapper([
          getBaseProviderWrapper(),
          getIconProviderWrapper(),
          getErrorProviderWrapper(),
          getInterpolationProviderWrapper(),
          getRouterWrapper({ location: '/ma-dev-test/train/pipelines' }),
          getServiceProviderWrapper({ request }),
        ])
      );
    }

    async function openResumeGroup(user: ReturnType<typeof userEvent.setup>) {
      await user.click(screen.getByText('Select run to resume from'));
    }

    async function selectSourceRun(user: ReturnType<typeof userEvent.setup>) {
      await user.click(await screen.findByRole('combobox', { name: /pipeline run/i }));
      await user.click(await screen.findByText(new RegExp(SOURCE_RUN)));
    }

    it('offers only finished runs of this pipeline', async () => {
      const user = userEvent.setup();
      renderForm(
        createQueryMockRouter({
          ListRevision: { revisionList: { items: [] } },
          CreatePipelineRun: {},
          ListPipelineRun: runListResponse,
          GetPipelineRun: sourceRunResponse,
        })
      );

      await screen.findByRole('dialog', { name: 'Start new pipeline run' });
      await openResumeGroup(user);
      await user.click(await screen.findByRole('combobox', { name: /pipeline run/i }));

      expect(await screen.findByText(new RegExp(SOURCE_RUN))).toBeInTheDocument();
      // Excluded: belongs to another pipeline, and is still running
      expect(screen.queryByText(/run-other-pipeline/)).not.toBeInTheDocument();
      expect(screen.queryByText(/run-still-running/)).not.toBeInTheDocument();
    });

    it('populates the step picker from Execute Workflow sub-steps once a run is chosen', async () => {
      const user = userEvent.setup();
      renderForm(
        createQueryMockRouter({
          ListRevision: { revisionList: { items: [] } },
          CreatePipelineRun: {},
          ListPipelineRun: runListResponse,
          GetPipelineRun: sourceRunResponse,
        })
      );

      await screen.findByRole('dialog', { name: 'Start new pipeline run' });
      await openResumeGroup(user);

      // Disabled until a source run supplies the option list
      expect(screen.getByRole('combobox', { name: /steps/i })).toBeDisabled();

      await selectSourceRun(user);

      const stepPicker = await screen.findByRole('combobox', { name: /steps/i });
      await waitFor(() => expect(stepPicker).not.toBeDisabled());
      await user.click(stepPicker);

      expect(await screen.findByText('feature_gen')).toBeInTheDocument();
      expect(screen.getByText('train_model')).toBeInTheDocument();
      // Platform stages and informational Buildkite cards are not resumable DAG tasks.
      expect(screen.queryByText('Image Build')).not.toBeInTheDocument();
      expect(screen.queryByText('Verify Buildkite artifacts')).not.toBeInTheDocument();
    });

    it('submits resumeFrom using step displayName, not the task path', async () => {
      const user = userEvent.setup();
      const mockRequest = createQueryMockRouter({
        ListRevision: { revisionList: { items: [] } },
        CreatePipelineRun: {},
        ListPipelineRun: runListResponse,
        GetPipelineRun: sourceRunResponse,
      });
      renderForm(mockRequest);

      const dialog = await screen.findByRole('dialog', { name: 'Start new pipeline run' });
      await openResumeGroup(user);
      await selectSourceRun(user);

      const stepPicker = await screen.findByRole('combobox', { name: /steps/i });
      await waitFor(() => expect(stepPicker).not.toBeDisabled());
      await user.click(stepPicker);
      await user.click(await screen.findByText('feature_gen'));

      await selectEnvironment(user, dialog, 'Development');
      await user.click(within(dialog).getByRole('button', { name: 'Run' }));

      await waitFor(() => {
        expect(mockRequest).toHaveBeenCalledWith(
          'CreatePipelineRun',
          expect.objectContaining({
            spec: expect.objectContaining({
              resume: {
                pipelineRun: { name: SOURCE_RUN, namespace: 'ma-dev-test' },
                resumeFrom: ['feature_gen'],
              },
            }) as Record<string, unknown>,
          }),
          {}
        );
      });
    });

    it('submits resume without resumeFrom when no step is picked', async () => {
      const user = userEvent.setup();
      const mockRequest = createQueryMockRouter({
        ListRevision: { revisionList: { items: [] } },
        CreatePipelineRun: {},
        ListPipelineRun: runListResponse,
        GetPipelineRun: sourceRunResponse,
      });
      renderForm(mockRequest);

      const dialog = await screen.findByRole('dialog', { name: 'Start new pipeline run' });
      await openResumeGroup(user);
      await selectSourceRun(user);
      await selectEnvironment(user, dialog, 'Development');
      await user.click(within(dialog).getByRole('button', { name: 'Run' }));

      await waitFor(() => {
        expect(mockRequest).toHaveBeenCalledWith(
          'CreatePipelineRun',
          expect.objectContaining({
            spec: expect.objectContaining({
              resume: { pipelineRun: { name: SOURCE_RUN, namespace: 'ma-dev-test' } },
            }) as Record<string, unknown>,
          }),
          {}
        );
      });
    });

    it('omits the resume spec entirely when the group is opened but nothing is chosen', async () => {
      const user = userEvent.setup();
      const router = createQueryMockRouter({
        ListRevision: { revisionList: { items: [] } },
        CreatePipelineRun: {},
        ListPipelineRun: runListResponse,
        GetPipelineRun: sourceRunResponse,
      });

      // Captures the payload so the assertion can check for the *absence* of a key,
      // which call matchers express poorly.
      const submitted: PipelineRun[] = [];
      const request: typeof router = Object.assign(
        (queryName: string, args: object, headers?: Record<string, string>) => {
          if (queryName === 'CreatePipelineRun') {
            submitted.push(args as PipelineRun);
          }
          return router(queryName, args, headers);
        },
        { getCall: router.getCall }
      );

      renderForm(request);

      const dialog = await screen.findByRole('dialog', { name: 'Start new pipeline run' });
      await openResumeGroup(user);
      await selectEnvironment(user, dialog, 'Development');
      await user.click(within(dialog).getByRole('button', { name: 'Run' }));

      await waitFor(() => {
        expect(submitted).toHaveLength(1);
      });
      expect(submitted[0].spec.resume).toBeUndefined();
    });
  });

  it('falls back to the most recently updated revision when the pipeline has no latest pointer', async () => {
    const user = userEvent.setup();
    const fallbackRevision = {
      name: 'pipeline-test-pipeline-5c4d3e2f1a0b',
      namespace: 'ma-dev-test',
    };
    const mockRequest = createQueryMockRouter({
      CreatePipelineRun: {},
      ListRevision: {
        revisionList: {
          items: [
            { metadata: fallbackRevision },
            { metadata: { name: 'pipeline-test-pipeline-older', namespace: 'ma-dev-test' } },
          ],
        },
      },
    });
    const record = {
      metadata: { name: 'test-pipeline', namespace: 'ma-dev-test' },
      spec: { owner: { name: 'test-owner' } },
    };

    render(
      <CreatePipelineRunForm record={record} onClose={vi.fn()} />,
      buildWrapper([
        getBaseProviderWrapper(),
        getIconProviderWrapper(),
        getErrorProviderWrapper(),
        getInterpolationProviderWrapper(),
        getRouterWrapper({ location: '/ma-dev-test/train/pipelines' }),
        getServiceProviderWrapper({ request: mockRequest }),
      ])
    );

    const dialog = await screen.findByRole('dialog', { name: 'Start new pipeline run' });
    await waitFor(() => {
      expect(within(dialog).getByRole('textbox', { name: 'Revision ID' })).toHaveValue(
        fallbackRevision.name
      );
    });
    await selectEnvironment(user, dialog, 'Development');
    await user.click(within(dialog).getByRole('button', { name: 'Run' }));

    await waitFor(() => {
      expect(mockRequest).toHaveBeenCalledWith(
        'CreatePipelineRun',
        expect.objectContaining({
          spec: expect.objectContaining({ revision: fallbackRevision }) as Record<string, unknown>,
        }),
        {}
      );
    });
  });

  it('disables submit with the error as tooltip when the revision lookup fails', async () => {
    const user = userEvent.setup();
    const router = createQueryMockRouter({
      ListRevision: { revisionList: { items: [] } },
      CreatePipelineRun: {},
    });
    const request = vi.fn(
      (name: string, args: unknown, headers?: Record<string, string>): Promise<unknown> =>
        name === 'ListRevision'
          ? Promise.reject(new Error('lookup failed'))
          : router(name, args, headers)
    );
    const record = {
      metadata: { name: 'test-pipeline', namespace: 'ma-dev-test' },
      spec: { owner: { name: 'test-owner' } },
    };

    render(
      <CreatePipelineRunForm record={record} onClose={vi.fn()} />,
      buildWrapper([
        getBaseProviderWrapper(),
        getIconProviderWrapper(),
        getErrorProviderWrapper(),
        getInterpolationProviderWrapper(),
        getRouterWrapper({ location: '/ma-dev-test/train/pipelines' }),
        getServiceProviderWrapper({ request }),
      ])
    );

    const dialog = await screen.findByRole('dialog', { name: 'Start new pipeline run' });
    const runButton = within(dialog).getByRole('button', { name: 'Run' });
    expect(runButton).toBeDisabled();
    await user.hover(runButton.parentElement!);
    expect(
      await screen.findByText(/Could not load the pipeline's latest revision\./)
    ).toBeInTheDocument();
    expect(request.mock.calls.map(([name]) => name)).not.toContain('CreatePipelineRun');
  });

  it('disables submit while the revision lookup is still loading', async () => {
    const user = userEvent.setup();
    const router = createQueryMockRouter({
      ListRevision: { revisionList: { items: [] } },
      CreatePipelineRun: {},
    });
    const request = vi.fn(
      (name: string, args: unknown, headers?: Record<string, string>): Promise<unknown> =>
        name === 'ListRevision' ? new Promise<never>(() => undefined) : router(name, args, headers)
    );
    const record = {
      metadata: { name: 'test-pipeline', namespace: 'ma-dev-test' },
      spec: { owner: { name: 'test-owner' } },
    };

    render(
      <CreatePipelineRunForm record={record} onClose={vi.fn()} />,
      buildWrapper([
        getBaseProviderWrapper(),
        getIconProviderWrapper(),
        getErrorProviderWrapper(),
        getInterpolationProviderWrapper(),
        getRouterWrapper({ location: '/ma-dev-test/train/pipelines' }),
        getServiceProviderWrapper({ request }),
      ])
    );

    const dialog = await screen.findByRole('dialog', { name: 'Start new pipeline run' });
    const runButton = within(dialog).getByRole('button', { name: 'Run' });
    expect(runButton).toBeDisabled();
    await user.hover(runButton.parentElement!);
    expect(await screen.findByText(/Loading the pipeline's latest revision/)).toBeInTheDocument();
    expect(request.mock.calls.map(([name]) => name)).not.toContain('CreatePipelineRun');
  });
});
