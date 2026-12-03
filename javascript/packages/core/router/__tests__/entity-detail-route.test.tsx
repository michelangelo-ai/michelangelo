import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { vi } from 'vitest';

import { ActionHierarchy } from '#core/components/actions/types';
import { CellType } from '#core/components/cell/constants';
import { buildTableConfigFactory } from '#core/components/views/__fixtures__/table-config-factory';
import { buildExecutionSchemaFactory } from '#core/components/views/execution/__fixtures__/execution-schema-factory';
import { interpolate } from '#core/interpolation/interpolate';
import { buildWrapper } from '#core/test/wrappers/build-wrapper';
import { getErrorProviderWrapper } from '#core/test/wrappers/get-error-provider-wrapper';
import { getRouterWrapper } from '#core/test/wrappers/get-router-wrapper';
import {
  createQueryMockRouter,
  getServiceProviderWrapper,
} from '#core/test/wrappers/get-service-provider-wrapper';
import {
  buildEntityConfigFactory,
  buildPhaseConfigFactory,
} from '../__fixtures__/phase-config-factory';
import { EntityDetailRoute } from '../entity-detail-route';

import type { ActionComponentProps } from '#core/components/actions/types';
import type {
  CustomDetailPageConfig,
  TableDetailPageConfig,
} from '#core/components/views/detail-view/types/detail-view-schema-types';

describe('EntityDetailRoute', () => {
  const buildEntity = buildEntityConfigFactory({
    id: 'runs',
    name: 'Pipeline Runs',
    service: 'pipelineRun',
  });
  const buildExecutionSchema = buildExecutionSchemaFactory();
  const buildTableConfig = buildTableConfigFactory();
  const buildPhase = buildPhaseConfigFactory();

  test('renders execution tab', async () => {
    const testPhases = {
      train: buildPhase({
        id: 'train',
        entities: [
          buildEntity({
            views: [
              {
                type: 'detail',
                metadata: [
                  {
                    id: 'metadata.creationTimestamp',
                    label: 'Created',
                    type: CellType.DATE,
                  },
                  { id: 'status.state', label: 'State', type: CellType.STATE },
                ],
                pages: [
                  {
                    id: 'execution',
                    label: 'Execution',
                    ...buildExecutionSchema(),
                  },
                ],
              },
            ],
          }),
        ],
      }),
    };

    const mockEntityData = {
      pipelineRun: {
        metadata: {
          creationTimestamp: '2022-01-01T00:00:00Z',
        },
        status: {
          state: 'RUNNING',
          steps: [
            {
              displayName: 'Data Preparation',
              state: 'SUCCEEDED',
              subSteps: [],
            },
            {
              displayName: 'Model Training',
              state: 'RUNNING',
              subSteps: [],
            },
          ],
        },
      },
    };
    const mockRequest = vi.fn().mockResolvedValue(mockEntityData);

    render(
      <EntityDetailRoute phases={testPhases} />,
      buildWrapper([
        getErrorProviderWrapper(),
        getRouterWrapper({
          location: '/myproject/train/runs/run-123',
        }),
        getServiceProviderWrapper({ request: mockRequest }),
      ])
    );

    expect(screen.getByRole('button', { name: /go back/i })).toBeInTheDocument();
    // Subtitle is the entity config's name ("Pipeline Runs"), singularized and capitalized.
    expect(screen.getByText('Pipeline Run')).toBeInTheDocument();
    expect(screen.getByText('run-123')).toBeInTheDocument(); // title from URL entityId

    // Wait for and verify metadata is rendered
    expect(await screen.findByText('State')).toBeInTheDocument();
    expect(await screen.findByText('Running')).toBeInTheDocument();

    // Verify minimal execution tab functionality
    expect(screen.getByText('Execution')).toBeInTheDocument();
    await screen.findAllByText('Data Preparation');
    await screen.findAllByText('Model Training');
  });

  test('singularizes and capitalizes the entity name for the header subtitle', async () => {
    const testPhases = {
      train: buildPhase({
        id: 'train',
        entities: [
          buildEntityConfigFactory({ id: 'triggers', name: 'triggers', service: 'triggerRun' })({
            views: [
              {
                type: 'detail',
                metadata: [],
                pages: [
                  {
                    id: 'overview',
                    label: 'Overview',
                    type: 'custom',
                    component: () => <div>Overview</div>,
                  } as CustomDetailPageConfig,
                ],
              },
            ],
          }),
        ],
      }),
    };

    const mockRequest = vi.fn().mockResolvedValue({
      triggerRun: {
        metadata: { creationTimestamp: '2022-01-01T00:00:00Z' },
        status: { state: 'SUCCESS' },
      },
    });

    render(
      <EntityDetailRoute phases={testPhases} />,
      buildWrapper([
        getErrorProviderWrapper(),
        getRouterWrapper({ location: '/myproject/train/triggers/trigger-123' }),
        getServiceProviderWrapper({ request: mockRequest }),
      ])
    );

    // "triggers" (the plural, registered entity name) renders as singular "Trigger".
    expect(await screen.findByText('Trigger')).toBeInTheDocument();
    expect(screen.queryByText('triggers')).not.toBeInTheDocument();
  });

  describe('revision view', () => {
    const revisionedEntity = buildEntity({
      id: 'pipelines',
      name: 'pipelines',
      service: 'pipeline',
      revisioned: true,
      actions: [
        {
          display: { label: 'Delete' },
          hierarchy: ActionHierarchy.PRIMARY,
          operation: { type: 'mutation', mutation: { mutationName: 'DeletePipeline' } },
        },
      ],
      views: [
        {
          type: 'detail',
          metadata: [
            { id: 'spec.content.spec.owner.name', label: 'Owner', type: CellType.TEXT },
            { id: 'spec.content.spec.commit.branch', label: 'Branch', type: CellType.TEXT },
          ],
          pages: [
            {
              id: 'overview',
              label: 'Overview',
              type: 'custom',
              component: ({
                data,
              }: {
                data: { spec?: { content?: { metadata?: { name?: string } } } } | undefined;
              }) => <div>Page for {data?.spec?.content?.metadata?.name}</div>,
            } as CustomDetailPageConfig,
          ],
        },
      ],
    });

    const livePipeline = {
      pipeline: {
        metadata: { name: 'My-Pipeline' },
        spec: { owner: { name: 'live-owner' }, commit: { branch: 'main' } },
      },
    };
    const revision = {
      revision: {
        metadata: { name: 'pipeline-my-pipeline-3f2a1b9c0d4e' },
        spec: {
          revisionId: '3f2a1b9c0d4e5f6a7b8c',
          content: {
            metadata: { name: 'My-Pipeline' },
            spec: { owner: { name: 'snapshot-owner' }, commit: { branch: 'feature/x' } },
          },
        },
      },
    };
    const revisionList = {
      revisionList: {
        items: [
          {
            metadata: {
              name: 'pipeline-my-pipeline-aaaaaaaaaaaa',
              creationTimestamp: '2023-11-14T22:13:20Z',
            },
            spec: { revisionId: 'aaaaaaaaaaaa0000', gitCommit: { branch: 'main' } },
          },
          {
            metadata: {
              name: 'pipeline-my-pipeline-3f2a1b9c0d4e',
              creationTimestamp: '2020-09-13T12:26:40Z',
            },
            spec: { revisionId: '3f2a1b9c0d4e5f6a7b8c', gitCommit: { branch: 'topic/y' } },
          },
        ],
      },
    };

    test('loads the revision snapshot when revisionId is in the query string', async () => {
      const testPhases = {
        train: buildPhase({ id: 'train', entities: [revisionedEntity] }),
      };
      const mockRequest = createQueryMockRouter({
        GetPipeline: livePipeline,
        GetRevision: revision,
        ListRevision: revisionList,
      });

      render(
        <EntityDetailRoute phases={testPhases} />,
        buildWrapper([
          getErrorProviderWrapper(),
          getRouterWrapper({
            location: '/myproject/train/pipelines/My-Pipeline?revisionId=3f2a1b9c0d4e5f6a7b8c',
          }),
          getServiceProviderWrapper({ request: mockRequest }),
        ])
      );

      // Metadata and pages read from the revision's spec.content, not the live pipeline.
      expect(await screen.findByText('snapshot-owner')).toBeInTheDocument();
      expect(screen.getByText('feature/x')).toBeInTheDocument();
      expect(screen.getByText('Page for My-Pipeline')).toBeInTheDocument();
      expect(screen.queryByText('live-owner')).not.toBeInTheDocument();

      // Header keeps the pipeline title and labels the revision.
      expect(screen.getByText('My-Pipeline')).toBeInTheDocument();
      expect(await screen.findByRole('button', { name: /Select revision/ })).toHaveTextContent(
        'Revision 3f2a1b9c0d4e'
      );

      expect(screen.getByRole('button', { name: 'Delete' })).toBeEnabled();

      // The Revision CR is fetched by its controller-derived name. The live pipeline is
      // fetched so the page knows which Revision is the latest.
      expect(mockRequest.getCall('GetRevision')?.args).toEqual({
        namespace: 'myproject',
        name: 'pipeline-my-pipeline-3f2a1b9c0d4e',
      });
      expect(mockRequest.getCall('GetPipeline')?.args).toEqual({
        namespace: 'myproject',
        name: 'My-Pipeline',
      });
    });

    test('badges the latest revision in the dropdown and on the trigger', async () => {
      const user = userEvent.setup();
      const testPhases = {
        train: buildPhase({ id: 'train', entities: [revisionedEntity] }),
      };
      const mockRequest = createQueryMockRouter({
        GetPipeline: {
          pipeline: {
            ...livePipeline.pipeline,
            status: { latestRevision: { name: 'pipeline-my-pipeline-aaaaaaaaaaaa' } },
          },
        },
        GetRevision: revision,
        ListRevision: revisionList,
      });

      render(
        <EntityDetailRoute phases={testPhases} />,
        buildWrapper([
          getErrorProviderWrapper(),
          getRouterWrapper({ location: '/myproject/train/pipelines/My-Pipeline/overview' }),
          getServiceProviderWrapper({ request: mockRequest }),
        ])
      );

      // A bare URL shows the latest Revision, so the trigger carries the badge.
      const trigger = await screen.findByRole('button', { name: /Select revision/ });
      expect(trigger).toHaveTextContent('Revision aaaaaaaaaaaa');
      expect(within(trigger).getByText('Latest')).toBeInTheDocument();

      await user.click(trigger);
      const latestOption = await screen.findByRole('option', { name: /Revision aaaaaaaaaaaa/ });
      const olderOption = screen.getByRole('option', { name: /Revision 3f2a1b9c0d4e/ });
      expect(within(latestOption).getByText('Latest')).toBeInTheDocument();
      expect(within(olderOption).queryByText('Latest')).not.toBeInTheDocument();

      // Switching to an older Revision drops the badge from the trigger.
      await user.click(olderOption);
      expect(await screen.findByText('snapshot-owner')).toBeInTheDocument();
      expect(
        within(screen.getByRole('button', { name: /Select revision/ })).queryByText('Latest')
      ).not.toBeInTheDocument();
      expect(screen.getByText(/Current search:/)).toHaveTextContent(
        'revisionId=3f2a1b9c0d4e5f6a7b8c'
      );

      // Picking the latest Revision again returns to the bare URL rather than pinning it.
      await user.click(screen.getByRole('button', { name: /Select revision/ }));
      await user.click(await screen.findByRole('option', { name: /Revision aaaaaaaaaaaa/ }));
      await waitFor(() => {
        expect(screen.getByText(/Current search:/)).not.toHaveTextContent('revisionId=');
      });
    });

    test('renders the latest revision for a bare entity URL', async () => {
      const testPhases = {
        train: buildPhase({ id: 'train', entities: [revisionedEntity] }),
      };
      const mockRequest = createQueryMockRouter({
        GetPipeline: {
          pipeline: {
            ...livePipeline.pipeline,
            status: { latestRevision: { name: 'pipeline-my-pipeline-3f2a1b9c0d4e' } },
          },
        },
        GetRevision: revision,
      });

      render(
        <EntityDetailRoute phases={testPhases} />,
        buildWrapper([
          getErrorProviderWrapper(),
          getRouterWrapper({ location: '/myproject/train/pipelines/My-Pipeline/overview' }),
          getServiceProviderWrapper({ request: mockRequest }),
        ])
      );

      // The latest Revision is resolved by the name status.latestRevision points at and rendered
      // in place.
      expect(await screen.findByText('snapshot-owner')).toBeInTheDocument();
      expect(screen.queryByText('live-owner')).not.toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Delete' })).toBeInTheDocument();
      expect(mockRequest.getCall('GetRevision')?.args).toEqual({
        namespace: 'myproject',
        name: 'pipeline-my-pipeline-3f2a1b9c0d4e',
      });
      expect(screen.queryByText(/revisionId=/)).not.toBeInTheDocument();
    });

    test('falls back to the most recently updated revision when the entity has no latestRevision', async () => {
      const testPhases = {
        train: buildPhase({ id: 'train', entities: [revisionedEntity] }),
      };
      const mockRequest = createQueryMockRouter({
        GetPipeline: livePipeline,
        GetRevision: revision,
        ListRevision: revisionList,
      });

      render(
        <EntityDetailRoute phases={testPhases} />,
        buildWrapper([
          getErrorProviderWrapper(),
          getRouterWrapper({ location: '/myproject/train/pipelines/My-Pipeline/overview' }),
          getServiceProviderWrapper({ request: mockRequest }),
        ])
      );

      expect(await screen.findByText('snapshot-owner')).toBeInTheDocument();
      expect(screen.queryByText('Entity not found')).not.toBeInTheDocument();
      // The list is sorted most recently updated first, so its first item is the fallback.
      expect(mockRequest.getCall('GetRevision')?.args).toEqual({
        namespace: 'myproject',
        name: 'pipeline-my-pipeline-aaaaaaaaaaaa',
      });
      // The selector shows the fallback revision, without claiming it is the pointed-at latest.
      const trigger = await screen.findByRole('button', { name: /Select revision/ });
      expect(trigger).toHaveTextContent('Revision aaaaaaaaaaaa');
      expect(within(trigger).queryByText('Latest')).not.toBeInTheDocument();
    });

    test('prefers status.latestRevision over the list fallback', async () => {
      const testPhases = {
        train: buildPhase({ id: 'train', entities: [revisionedEntity] }),
      };
      const mockRequest = createQueryMockRouter({
        GetPipeline: {
          pipeline: {
            ...livePipeline.pipeline,
            status: { latestRevision: { name: 'pipeline-my-pipeline-3f2a1b9c0d4e' } },
          },
        },
        GetRevision: revision,
        ListRevision: revisionList,
      });

      render(
        <EntityDetailRoute phases={testPhases} />,
        buildWrapper([
          getErrorProviderWrapper(),
          getRouterWrapper({ location: '/myproject/train/pipelines/My-Pipeline/overview' }),
          getServiceProviderWrapper({ request: mockRequest }),
        ])
      );

      expect(await screen.findByText('snapshot-owner')).toBeInTheDocument();
      expect(mockRequest.getCall('GetRevision')?.args).toEqual({
        namespace: 'myproject',
        name: 'pipeline-my-pipeline-3f2a1b9c0d4e',
      });
      // The detail page itself never needed the list; only the selector asks for it.
      expect(await screen.findByRole('button', { name: /Select revision/ })).toHaveTextContent(
        'Revision 3f2a1b9c0d4e'
      );
    });

    test('shows not found when a revisioned entity has no revisions at all', async () => {
      const testPhases = {
        train: buildPhase({ id: 'train', entities: [revisionedEntity] }),
      };
      const mockRequest = createQueryMockRouter({
        GetPipeline: livePipeline,
        GetRevision: revision,
        ListRevision: { revisionList: { items: [] } },
      });

      render(
        <EntityDetailRoute phases={testPhases} />,
        buildWrapper([
          getErrorProviderWrapper(),
          getRouterWrapper({ location: '/myproject/train/pipelines/My-Pipeline' }),
          getServiceProviderWrapper({ request: mockRequest }),
        ])
      );

      expect(await screen.findByText('Entity not found')).toBeInTheDocument();
      expect(screen.getByText(/No revision found\./)).toBeInTheDocument();
      expect(screen.queryByText('live-owner')).not.toBeInTheDocument();
      expect(mockRequest).not.toHaveBeenCalledWith(
        'GetRevision',
        expect.anything(),
        expect.anything()
      );
    });

    test('picking a revision from the header dropdown navigates to ?revisionId', async () => {
      const user = userEvent.setup();
      const testPhases = {
        train: buildPhase({ id: 'train', entities: [revisionedEntity] }),
      };
      const mockRequest = createQueryMockRouter({
        // status.latestRevision must be set here — unlike the "no revision" test below,
        // this one exercises the dropdown against an entity that already has a revision.
        GetPipeline: {
          pipeline: {
            ...livePipeline.pipeline,
            status: { latestRevision: { name: 'pipeline-my-pipeline-aaaaaaaaaaaa' } },
          },
        },
        GetRevision: revision,
        ListRevision: revisionList,
      });

      render(
        <EntityDetailRoute phases={testPhases} />,
        buildWrapper([
          getErrorProviderWrapper(),
          getRouterWrapper({ location: '/myproject/train/pipelines/My-Pipeline/overview' }),
          getServiceProviderWrapper({ request: mockRequest }),
        ])
      );

      await user.click(await screen.findByRole('button', { name: /Select revision/ }));
      const listbox = await screen.findByRole('listbox', { name: 'Revisions' });
      expect(listbox).toHaveTextContent('Revision aaaaaaaaaaaa');
      expect(listbox).toHaveTextContent('topic/y');

      await user.click(screen.getByRole('option', { name: /Revision 3f2a1b9c0d4e/ }));

      // The snapshot replaces the live record and the selection sticks to the trigger.
      expect(await screen.findByText('snapshot-owner')).toBeInTheDocument();
      expect(screen.getByRole('button', { name: /Select revision/ })).toHaveTextContent(
        'Revision 3f2a1b9c0d4e'
      );
      // getCall returns the first match; the mount also fires a GetRevision for
      // status.latestRevision, so the picked revision's call is the last one instead.
      const getRevisionCalls = vi
        .mocked(mockRequest)
        .mock.calls.filter(([name]) => name === 'GetRevision');
      expect(getRevisionCalls.at(-1)?.[1]).toEqual({
        namespace: 'myproject',
        name: 'pipeline-my-pipeline-3f2a1b9c0d4e',
      });
      expect(mockRequest.getCall('ListRevision')?.args).toMatchObject({
        namespace: 'myproject',
        listOptionsExt: {
          operation: {
            criterion: [
              { fieldName: 'revision.base_type', operator: 1, matchValue: 'Pipeline' },
              { fieldName: 'revision.base_resource_name', operator: 1, matchValue: 'My-Pipeline' },
            ],
          },
        },
      });
    });

    test('ignores revisionId for an entity that is not revisioned', async () => {
      // A non-revisioned entity's record is the live entity itself, with no `spec.content`
      // wrapper — so its config (unlike `revisionedEntity`'s) reads fields unprefixed.
      const nonRevisionedEntity = buildEntity({
        id: 'pipelines',
        name: 'pipelines',
        service: 'pipeline',
        revisioned: false,
        views: [
          {
            type: 'detail',
            metadata: [{ id: 'spec.owner.name', label: 'Owner', type: CellType.TEXT }],
            pages: [],
          },
        ],
      });
      const testPhases = {
        train: buildPhase({
          id: 'train',
          entities: [nonRevisionedEntity],
        }),
      };
      const mockRequest = createQueryMockRouter({
        GetPipeline: livePipeline,
        GetRevision: revision,
        ListRevision: revisionList,
      });

      render(
        <EntityDetailRoute phases={testPhases} />,
        buildWrapper([
          getErrorProviderWrapper(),
          getRouterWrapper({
            location: '/myproject/train/pipelines/My-Pipeline?revisionId=3f2a1b9c0d4e5f6a7b8c',
          }),
          getServiceProviderWrapper({ request: mockRequest }),
        ])
      );

      expect(await screen.findByText('live-owner')).toBeInTheDocument();
      expect(screen.queryByText(/^Revision /)).not.toBeInTheDocument();
      expect(mockRequest).not.toHaveBeenCalledWith(
        'GetRevision',
        expect.anything(),
        expect.anything()
      );
    });
  });

  test('renders custom detail pages and navigates between them', async () => {
    const user = userEvent.setup();

    const testPhases = {
      train: buildPhase({
        id: 'train',
        entities: [
          buildEntity({
            views: [
              {
                type: 'detail',
                metadata: [{ id: 'status.state', label: 'State', type: CellType.STATE }],
                pages: [
                  {
                    id: 'first-page',
                    label: 'First page',
                    type: 'custom',
                    component: () => <div>First page component</div>,
                  } as CustomDetailPageConfig,
                  {
                    id: 'second-page',
                    label: 'Second page',
                    type: 'custom',
                    component: () => <div>Second page component</div>,
                  } as CustomDetailPageConfig,
                ],
              },
            ],
          }),
        ],
      }),
    };

    const mockRequest = vi.fn().mockResolvedValue({
      pipelineRun: {
        metadata: {
          creationTimestamp: '2022-01-01T00:00:00Z',
        },
        status: {
          state: 'SUCCESS',
        },
      },
    });

    render(
      <EntityDetailRoute phases={testPhases} />,
      buildWrapper([
        getErrorProviderWrapper(),
        getRouterWrapper({ location: '/myproject/train/runs/run-123' }),
        getServiceProviderWrapper({ request: mockRequest }),
      ])
    );

    await screen.findByText('First page component');
    await user.click(await screen.findByText('Second page'));
    await screen.findByText('Second page component');
    expect(
      screen.getByText('Current pathname: /myproject/train/runs/run-123/second-page')
    ).toBeInTheDocument();
  });

  test('handles unknown page types', () => {
    const testPhases = {
      train: buildPhase({
        id: 'train',
        entities: [
          buildEntity({
            views: [
              {
                type: 'detail',
                metadata: [{ id: 'status.state', label: 'State', type: CellType.STATE }],
                pages: [
                  // cast: testing runtime behavior with an unknown page type; not representable in
                  // the type-safe union
                  { id: 'unknown-type', label: 'Unknown Type', type: 'some-unknown-type' } as never,
                  {
                    id: 'execution',
                    label: 'Execution',
                    ...buildExecutionSchema(),
                  },
                ],
              },
            ],
          }),
        ],
      }),
    };

    const mockRequest = vi.fn().mockResolvedValue({
      pipelineRun: {
        metadata: {
          creationTimestamp: '2022-01-01T00:00:00Z',
        },
        status: {
          state: 'SUCCESS',
        },
      },
    });

    render(
      <EntityDetailRoute phases={testPhases} />,
      buildWrapper([
        getErrorProviderWrapper(),
        getRouterWrapper({ location: '/myproject/train/runs/run-123' }),
        getServiceProviderWrapper({ request: mockRequest }),
      ])
    );

    // Should render tabs even with unknown types
    expect(screen.getByText('Unknown Type')).toBeInTheDocument();
    expect(screen.getByText('Execution')).toBeInTheDocument();

    expect(screen.getByText("Page type 'some-unknown-type' not yet supported")).toBeInTheDocument();
  });

  test('handles empty pages array', async () => {
    const testPhases = {
      train: buildPhase({
        id: 'train',
        entities: [
          buildEntity({
            views: [
              {
                type: 'detail',
                metadata: [{ id: 'status.state', label: 'State', type: CellType.STATE }],
                pages: [],
              },
            ],
          }),
        ],
      }),
    };

    const mockRequest = vi.fn().mockResolvedValue({
      pipelineRun: {
        metadata: {
          creationTimestamp: '2022-01-01T00:00:00Z',
        },
        status: {
          state: 'SUCCESS',
        },
      },
    });

    render(
      <EntityDetailRoute phases={testPhases} />,
      buildWrapper([
        getErrorProviderWrapper(),
        getRouterWrapper({ location: '/myproject/train/runs/run-123' }),
        getServiceProviderWrapper({ request: mockRequest }),
      ])
    );

    // Should still render header and metadata
    expect(screen.getByText('Pipeline Run')).toBeInTheDocument();
    await screen.findByText('Success');

    expect(screen.getByText('No tabs available')).toBeInTheDocument();
  });

  test('redirects to first tab if entityTab is invalid', async () => {
    const testPhases = {
      train: buildPhase({
        id: 'train',
        entities: [
          buildEntity({
            views: [
              {
                type: 'detail',
                metadata: [{ id: 'status.state', label: 'State', type: CellType.STATE }],
                pages: [
                  {
                    id: 'execution',
                    label: 'Execution',
                    ...buildExecutionSchema(),
                  },
                ],
              },
            ],
          }),
        ],
      }),
    };

    const mockRequest = vi.fn().mockResolvedValue({
      pipelineRun: {
        metadata: {
          creationTimestamp: '2022-01-01T00:00:00Z',
        },
        status: {
          state: 'SUCCESS',
        },
      },
    });

    render(
      <EntityDetailRoute phases={testPhases} />,
      buildWrapper([
        getErrorProviderWrapper(),
        getRouterWrapper({ location: '/myproject/train/runs/run-123/invalid-tab' }),
        getServiceProviderWrapper({ request: mockRequest }),
      ])
    );

    await screen.findByText('Execution');
    await screen.findByText('Current pathname: /myproject/train/runs/run-123/execution');
  });

  test('handles error when entity not found', async () => {
    const testPhases = {
      train: buildPhase({
        id: 'train',
        entities: [
          buildEntity({
            views: [
              {
                type: 'detail',
                metadata: [{ id: 'status.state', label: 'State', type: CellType.STATE }],
                pages: [
                  {
                    id: 'execution',
                    label: 'Execution',
                    ...buildExecutionSchema(),
                  },
                ],
              },
            ],
          }),
        ],
      }),
    };

    const mockRequest = vi.fn().mockRejectedValue(new Error('Entity not found'));

    render(
      <EntityDetailRoute phases={testPhases} />,
      buildWrapper([
        getErrorProviderWrapper(),
        getRouterWrapper({
          location: '/myproject/train/runs/run-123',
        }),
        getServiceProviderWrapper({ request: mockRequest }),
      ])
    );

    await screen.findByText('Entity not found');
    expect(screen.getByRole('button', { name: /Back to list/i })).toBeInTheDocument();
  });

  test('handles error when entity not found', async () => {
    const testPhases = {
      train: buildPhase({
        id: 'train',
        entities: [
          buildEntity({
            views: [
              {
                type: 'detail',
                metadata: [{ id: 'status.state', label: 'State', type: CellType.STATE }],
                pages: [
                  {
                    id: 'execution',
                    label: 'Execution',
                    ...buildExecutionSchema(),
                  },
                ],
              },
            ],
          }),
        ],
      }),
    };

    const mockRequest = vi.fn().mockRejectedValue(new Error('Entity not found'));

    render(
      <EntityDetailRoute phases={testPhases} />,
      buildWrapper([
        getErrorProviderWrapper(),
        getRouterWrapper({
          location: '/myproject/train/runs/run-123',
        }),
        getServiceProviderWrapper({ request: mockRequest }),
      ])
    );

    await screen.findByText('Entity not found');
    expect(screen.getByRole('button', { name: /Back to list/i })).toBeInTheDocument();
  });

  test('table does not fetch data when query is disabled', async () => {
    const testPhases = {
      train: buildPhase({
        id: 'train',
        entities: [
          buildEntity({
            views: [
              {
                type: 'detail',
                metadata: [{ id: 'status.state', label: 'State', type: CellType.STATE }],
                pages: [
                  {
                    id: 'runs-table',
                    label: 'Related Runs',
                    type: 'table',
                    queryConfig: {
                      service: 'pipelineRun',
                      serviceOptions: {},
                      clientOptions: { enabled: false },
                    },
                    tableConfig: buildTableConfig({
                      columns: [{ id: 'name', label: 'Run Name', type: CellType.TEXT }],
                    }),
                  },
                ],
              },
            ],
          }),
        ],
      }),
    };

    const mockEntityData = {
      pipelineRun: {
        metadata: {
          creationTimestamp: '2022-01-01T00:00:00Z',
        },
        status: {
          state: 'SUCCESS',
        },
      },
    };

    const mockRequest = createQueryMockRouter({
      GetPipelineRun: mockEntityData,
      ListPipelineRun: { pipelineRunList: { items: [{ name: 'Should Not Appear' }] } },
    });

    render(
      <EntityDetailRoute phases={testPhases} />,
      buildWrapper([
        getErrorProviderWrapper(),
        getRouterWrapper({
          location: '/myproject/train/runs/run-123',
        }),
        getServiceProviderWrapper({ request: mockRequest }),
      ])
    );

    // Verify detail view loads
    await screen.findByText('Success');
    expect(screen.getByText('Related Runs')).toBeInTheDocument();

    // Verify table query was never called due to enabled: false
    expect(mockRequest).not.toHaveBeenCalledWith('ListPipelineRun', expect.anything());
    expect(screen.queryByText('Should Not Appear')).not.toBeInTheDocument();
  });

  test('table respects custom service options from config', async () => {
    const testPhases = {
      train: buildPhase({
        id: 'train',
        entities: [
          buildEntity({
            views: [
              {
                type: 'detail',
                metadata: [{ id: 'status.state', label: 'State', type: CellType.STATE }],
                pages: [
                  {
                    id: 'filtered-runs',
                    label: 'Filtered Runs',
                    type: 'table',
                    queryConfig: {
                      service: 'pipelineRun',
                      serviceOptions: {
                        filter: 'status=SUCCESS',
                        limit: 10,
                      },
                    },
                    tableConfig: buildTableConfig({
                      columns: [{ id: 'name', label: 'Run Name', type: CellType.TEXT }],
                    }),
                  },
                ],
              },
            ],
          }),
        ],
      }),
    };

    const mockEntityData = {
      pipelineRun: {
        metadata: { creationTimestamp: '2022-01-01T00:00:00Z' },
        status: { state: 'SUCCESS' },
      },
    };

    const mockRequest = createQueryMockRouter({
      GetPipelineRun: mockEntityData,
      'ListPipelineRun:{"filter":"status=SUCCESS","limit":10,"namespace":"myproject"}': {
        pipelineRunList: { items: [{ name: 'Filtered Success Run' }] },
      },
    });

    render(
      <EntityDetailRoute phases={testPhases} />,
      buildWrapper([
        getErrorProviderWrapper(),
        getRouterWrapper({
          location: '/myproject/train/runs/run-123',
        }),
        getServiceProviderWrapper({ request: mockRequest }),
      ])
    );

    await screen.findByRole('row', { name: /Filtered Success Run/ });
  });

  test('handles table tab request failure gracefully', async () => {
    const testPhases = {
      train: buildPhase({
        id: 'train',
        entities: [
          buildEntity({
            views: [
              {
                type: 'detail',
                metadata: [{ id: 'status.state', label: 'State', type: CellType.STATE }],
                pages: [
                  {
                    id: 'runs-table',
                    label: 'Related Runs',
                    type: 'table',
                    queryConfig: {
                      service: 'pipelineRun',
                      endpoint: 'list',
                      serviceOptions: {},
                    },
                    tableConfig: buildTableConfig({
                      columns: [{ id: 'name', label: 'Run Name', type: CellType.TEXT }],
                    }),
                  } as TableDetailPageConfig,
                ],
              },
            ],
          }),
        ],
      }),
    };

    const mockEntityData = {
      pipelineRun: {
        metadata: {
          creationTimestamp: '2022-01-01T00:00:00Z',
        },
        status: {
          state: 'SUCCESS',
        },
      },
    };

    const mockRequest = createQueryMockRouter({
      GetPipelineRun: mockEntityData,
      ListPipelineRun: new Error('Table API Error'),
    });

    render(
      <EntityDetailRoute phases={testPhases} />,
      buildWrapper([
        getErrorProviderWrapper(),
        getRouterWrapper({
          location: '/myproject/train/runs/run-123',
        }),
        getServiceProviderWrapper({ request: mockRequest }),
      ])
    );

    await screen.findByText('Unable to fetch data for the table');
  });

  test('resolves interpolation at various configuration levels', async () => {
    const testPhases = {
      train: buildPhase({
        id: 'train',
        entities: [
          buildEntity({
            views: [
              {
                type: 'detail',
                metadata: [
                  { id: 'status.state', label: 'State', type: CellType.STATE },
                  {
                    id: 'metadata.name',
                    label: 'Name: ${page.metadata.name}',
                    type: CellType.TEXT,
                  },
                ],
                pages: [
                  {
                    id: 'interpolated-table',
                    label: 'Related Runs',
                    type: 'table',
                    queryConfig: {
                      endpoint: 'list',
                      service: 'pipelineRun',
                      serviceOptions: {
                        listOptions: {
                          labelSelector:
                            'pipelinerun.michelangelo/source-trigger=${page.metadata.name}',
                        },
                      },
                    },
                    tableConfig: buildTableConfig({
                      columns: [
                        {
                          id: 'metadata.name',
                          label: 'Run Name',
                          type: CellType.TEXT,
                          url: '/${studio.projectId}/${studio.phase}/runs/${row.metadata.name}?page=${page.metadata.name}',
                        },
                      ],
                    }),
                  },
                ],
              },
            ],
          }),
        ],
      }),
    };

    const mockRequest = createQueryMockRouter({
      GetPipelineRun: {
        pipelineRun: {
          metadata: {
            name: 'test-trigger-123',
            namespace: 'myproject',
            creationTimestamp: '2022-01-01T00:00:00Z',
          },
          status: { state: 'SUCCESS' },
        },
      },
      'ListPipelineRun:{"listOptions":{"labelSelector":"pipelinerun.michelangelo/source-trigger=test-trigger-123"},"namespace":"myproject"}':
        {
          pipelineRunList: {
            items: [
              {
                metadata: { name: 'run-1' },
                status: { state: 'SUCCESS' },
              },
              {
                metadata: { name: 'run-2' },
                status: { state: 'FAILED' },
              },
            ],
          },
        },
    });

    render(
      <EntityDetailRoute phases={testPhases} />,
      buildWrapper([
        getErrorProviderWrapper(),
        getRouterWrapper({
          location: '/myproject/train/runs/test-trigger-123',
        }),
        getServiceProviderWrapper({ request: mockRequest }),
      ])
    );

    // Resolve interpolation in metadata label
    await screen.findByText('Name: test-trigger-123');

    // Verify interpolation in serviceOptions worked by checking the table data loads
    await screen.findByRole('row', { name: /run-1/ });
    await screen.findByRole('row', { name: /run-2/ });

    // Verify interpolation of shared page/row data
    expect(screen.getByRole('link', { name: /run-1/ })).toHaveAttribute(
      'href',
      '/myproject/train/runs/run-1?page=test-trigger-123'
    );
    expect(screen.getByRole('link', { name: /run-2/ })).toHaveAttribute(
      'href',
      '/myproject/train/runs/run-2?page=test-trigger-123'
    );
  });

  test('renders entity-level actions in the detail page header', async () => {
    const user = userEvent.setup();
    const RunDialog = ({ onClose }: ActionComponentProps) => (
      <div role="dialog">
        Run form <button onClick={onClose}>Close</button>
      </div>
    );

    const testPhases = {
      train: buildPhase({
        id: 'train',
        entities: [
          buildEntity({
            actions: [
              {
                display: { label: 'Run', icon: 'playerPlay' },
                modal: { type: 'custom', component: RunDialog },
                hierarchy: ActionHierarchy.PRIMARY,
              },
            ],
            views: [
              {
                type: 'detail',
                metadata: [{ id: 'status.state', label: 'State', type: CellType.STATE }],
                pages: [
                  {
                    id: 'execution',
                    label: 'Execution',
                    ...buildExecutionSchema(),
                  },
                ],
              },
            ],
          }),
        ],
      }),
    };

    const mockRequest = vi.fn().mockResolvedValue({
      pipelineRun: {
        metadata: { creationTimestamp: '2022-01-01T00:00:00Z' },
        status: { state: 'SUCCESS', steps: [] },
      },
    });

    render(
      <EntityDetailRoute phases={testPhases} />,
      buildWrapper([
        getErrorProviderWrapper(),
        getRouterWrapper({ location: '/myproject/train/runs/run-123' }),
        getServiceProviderWrapper({ request: mockRequest }),
      ])
    );

    const runButton = await screen.findByRole('button', { name: 'Run' });
    expect(runButton).toBeInTheDocument();

    await user.click(runButton);
    expect(await screen.findByRole('dialog')).toHaveTextContent('Run form');

    await user.click(screen.getByRole('button', { name: 'Close' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  test('resolves interpolated action hierarchy in the detail page header', async () => {
    const StubDialog = () => <div role="dialog">Stub</div>;

    const testPhases = {
      train: buildPhase({
        id: 'train',
        entities: [
          buildEntity({
            actions: [
              {
                display: { label: 'Resume' },
                modal: { type: 'custom', component: StubDialog },
                hierarchy: interpolate(({ data }) => {
                  const record = data as { status?: { state?: string } } | undefined;
                  return record?.status?.state === 'PAUSED'
                    ? ActionHierarchy.PRIMARY
                    : ActionHierarchy.TERTIARY;
                }),
              },
            ],
            views: [
              {
                type: 'detail',
                metadata: [{ id: 'status.state', label: 'State', type: CellType.STATE }],
                pages: [{ id: 'execution', label: 'Execution', ...buildExecutionSchema() }],
              },
            ],
          }),
        ],
      }),
    };

    const mockRequest = vi.fn().mockResolvedValue({
      pipelineRun: {
        metadata: { creationTimestamp: '2022-01-01T00:00:00Z' },
        status: { state: 'PAUSED', steps: [] },
      },
    });

    render(
      <EntityDetailRoute phases={testPhases} />,
      buildWrapper([
        getErrorProviderWrapper(),
        getRouterWrapper({ location: '/myproject/train/runs/run-123' }),
        getServiceProviderWrapper({ request: mockRequest }),
      ])
    );

    // Hierarchy resolves to PRIMARY → renders as a direct button, not in overflow menu
    expect(await screen.findByRole('button', { name: 'Resume' })).toBeInTheDocument();
  });

  test('disables an entity-level action button based on the record and displays the message on hover', async () => {
    const user = userEvent.setup();
    const StubDialog = () => <div role="dialog">Stub</div>;

    const testPhases = {
      train: buildPhase({
        id: 'train',
        entities: [
          buildEntity({
            actions: [
              {
                display: { label: 'Run', icon: 'playerPlay' },
                modal: { type: 'custom', component: StubDialog },
                hierarchy: ActionHierarchy.PRIMARY,
                disabled: [
                  {
                    condition: interpolate(({ data }) => {
                      const record = data as { status?: { state?: string } } | undefined;
                      return record?.status?.state === 'RUNNING';
                    }),
                    message: 'Pipeline is already running',
                  },
                ],
              },
            ],
            views: [
              {
                type: 'detail',
                metadata: [{ id: 'status.state', label: 'State', type: CellType.STATE }],
                pages: [
                  {
                    id: 'execution',
                    label: 'Execution',
                    ...buildExecutionSchema(),
                  },
                ],
              },
            ],
          }),
        ],
      }),
    };

    const mockRequest = vi.fn().mockResolvedValue({
      pipelineRun: {
        metadata: { creationTimestamp: '2022-01-01T00:00:00Z' },
        status: { state: 'RUNNING', steps: [] },
      },
    });

    render(
      <EntityDetailRoute phases={testPhases} />,
      buildWrapper([
        getErrorProviderWrapper(),
        getRouterWrapper({ location: '/myproject/train/runs/run-123' }),
        getServiceProviderWrapper({ request: mockRequest }),
      ])
    );

    await screen.findByText('Running');
    const runButton = screen.getByRole('button', { name: 'Run' });
    expect(runButton).toBeDisabled();

    await user.click(runButton);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();

    await user.hover(runButton);
    expect(await screen.findByText('Pipeline is already running')).toBeInTheDocument();
  });

  describe('page navigation', () => {
    const detailPhases = {
      train: buildPhase({
        id: 'train',
        entities: [
          buildEntity({
            views: [
              {
                type: 'detail',
                metadata: [],
                pages: [
                  {
                    id: 'overview',
                    label: 'Overview',
                    type: 'custom',
                    component: () => <div>Overview content</div>,
                  } as CustomDetailPageConfig,
                  {
                    id: 'logs',
                    label: 'Logs',
                    type: 'custom',
                    component: () => <div>Logs content</div>,
                  } as CustomDetailPageConfig,
                ],
              },
            ],
          }),
        ],
      }),
    };

    test('pressing back from the detail page returns to the list', async () => {
      const user = userEvent.setup();
      const mockRequest = vi.fn().mockResolvedValue({
        pipelineRun: {
          metadata: { creationTimestamp: '2022-01-01T00:00:00Z' },
          status: { state: 'SUCCESS' },
        },
      });

      render(
        <EntityDetailRoute phases={detailPhases} />,
        buildWrapper([
          getErrorProviderWrapper(),
          getRouterWrapper({
            initialEntries: ['/myproject/train/runs', '/myproject/train/runs/run-123'],
            initialIndex: 1,
            showNavButtons: true,
          }),
          getServiceProviderWrapper({ request: mockRequest }),
        ])
      );

      await waitFor(() => {
        expect(
          screen.getByText('Current pathname: /myproject/train/runs/run-123/overview')
        ).toBeInTheDocument();
      });

      await user.click(screen.getByRole('button', { name: 'Browser back' }));

      expect(screen.getByText('Current pathname: /myproject/train/runs')).toBeInTheDocument();
    });

    test('switching tabs adds history entries so back navigates between tabs', async () => {
      const user = userEvent.setup();
      const mockRequest = vi.fn().mockResolvedValue({
        pipelineRun: {
          metadata: { creationTimestamp: '2022-01-01T00:00:00Z' },
          status: { state: 'SUCCESS' },
        },
      });

      render(
        <EntityDetailRoute phases={detailPhases} />,
        buildWrapper([
          getErrorProviderWrapper(),
          getRouterWrapper({
            initialEntries: ['/myproject/train/runs/run-123/overview'],
            showNavButtons: true,
          }),
          getServiceProviderWrapper({ request: mockRequest }),
        ])
      );

      await user.click(await screen.findByText('Logs'));
      expect(
        screen.getByText('Current pathname: /myproject/train/runs/run-123/logs')
      ).toBeInTheDocument();

      await user.click(screen.getByRole('button', { name: 'Browser back' }));
      expect(
        screen.getByText('Current pathname: /myproject/train/runs/run-123/overview')
      ).toBeInTheDocument();
    });

    test('pressing forward after back returns to the detail page', async () => {
      const user = userEvent.setup();
      const mockRequest = vi.fn().mockResolvedValue({
        pipelineRun: {
          metadata: { creationTimestamp: '2022-01-01T00:00:00Z' },
          status: { state: 'SUCCESS' },
        },
      });

      render(
        <EntityDetailRoute phases={detailPhases} />,
        buildWrapper([
          getErrorProviderWrapper(),
          getRouterWrapper({
            initialEntries: ['/myproject/train/runs', '/myproject/train/runs/run-123'],
            initialIndex: 1,
            showNavButtons: true,
          }),
          getServiceProviderWrapper({ request: mockRequest }),
        ])
      );

      await waitFor(() => {
        expect(
          screen.getByText('Current pathname: /myproject/train/runs/run-123/overview')
        ).toBeInTheDocument();
      });

      await user.click(screen.getByRole('button', { name: 'Browser back' }));
      expect(screen.getByText('Current pathname: /myproject/train/runs')).toBeInTheDocument();

      await user.click(screen.getByRole('button', { name: 'Browser forward' }));

      expect(
        screen.getByText('Current pathname: /myproject/train/runs/run-123/overview')
      ).toBeInTheDocument();
      expect(screen.getByText('Overview content')).toBeInTheDocument();
    });

    test('pressing forward after tab back navigates between tabs', async () => {
      const user = userEvent.setup();
      const mockRequest = vi.fn().mockResolvedValue({
        pipelineRun: {
          metadata: { creationTimestamp: '2022-01-01T00:00:00Z' },
          status: { state: 'SUCCESS' },
        },
      });

      render(
        <EntityDetailRoute phases={detailPhases} />,
        buildWrapper([
          getErrorProviderWrapper(),
          getRouterWrapper({
            initialEntries: ['/myproject/train/runs/run-123/overview'],
            showNavButtons: true,
          }),
          getServiceProviderWrapper({ request: mockRequest }),
        ])
      );

      await user.click(await screen.findByText('Logs'));
      expect(
        screen.getByText('Current pathname: /myproject/train/runs/run-123/logs')
      ).toBeInTheDocument();

      await user.click(screen.getByRole('button', { name: 'Browser back' }));
      expect(
        screen.getByText('Current pathname: /myproject/train/runs/run-123/overview')
      ).toBeInTheDocument();

      await user.click(screen.getByRole('button', { name: 'Browser forward' }));
      expect(
        screen.getByText('Current pathname: /myproject/train/runs/run-123/logs')
      ).toBeInTheDocument();
    });
  });
});
