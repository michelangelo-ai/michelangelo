import { useMemo } from 'react';
import { useStyletron } from 'baseui';
import { Button, KIND, SHAPE, SIZE } from 'baseui/button';

import { ActionsButtons } from '#core/components/actions/actions-buttons/actions-buttons';
import { Icon } from '#core/components/icon/icon';
import { TruncatedText } from '#core/components/truncated-text/truncated-text';
import { useInterpolationResolver } from '#core/interpolation/use-interpolation-resolver';
import { DetailHeaderContainer } from './styled-components';

import type { Theme } from 'baseui/theme';
import type { ActionConfig } from '#core/components/actions/types';
import type { DetailViewHeaderProps } from './types';

export function DetailViewHeader({
  subtitle,
  title,
  titleEnhancer,
  onGoBack,
  children,
  actions,
  record,
  loading,
}: DetailViewHeaderProps) {
  const [css, theme] = useStyletron();
  const resolve = useInterpolationResolver();
  const resolvedActions = useMemo(
    // cast: resolver returns unknown; always ActionConfig[] after interpolation; see #1424
    () => (actions ? (resolve(actions, { page: record }) as ActionConfig[]) : undefined),
    [resolve, actions, record]
  );

  return (
    <DetailHeaderContainer>
      <div
        className={css({
          display: 'flex',
          gap: theme.sizing.scale800,
          justifyContent: 'flex-start',
          alignItems: 'flex-end',
        })}
      >
        <h5 className={css({ margin: 0, maxWidth: '50%' })}>
          {subtitle && (
            <div
              className={css({
                ...theme.typography.LabelSmall,
                color: theme.colors.contentTertiary,
                marginBottom: theme.sizing.scale300,
              })}
            >
              {subtitle}
            </div>
          )}
          <div
            className={css({
              display: 'flex',
              alignItems: 'center',
              gap: theme.sizing.scale300,
              minWidth: 0,
            })}
          >
            {onGoBack && (
              <Button
                aria-label="Go back"
                onClick={onGoBack}
                kind={KIND.tertiary}
                shape={SHAPE.circle}
                size={SIZE.compact}
                overrides={{
                  BaseButton: {
                    style: ({ $theme }: { $theme: Theme }) => ({
                      flexShrink: 0,
                      ':hover': {
                        backgroundColor: $theme.colors.contentInverseSecondary,
                      },
                    }),
                  },
                }}
              >
                <Icon name="arrowLeft" size={theme.sizing.scale700} />
              </Button>
            )}
            <div className={css({ minWidth: 0, flex: '1 1 auto', overflow: 'hidden' })}>
              <TruncatedText
                overrides={{
                  Anchor: {
                    style: { ...theme.typography.HeadingSmall },
                  },
                }}
              >
                {title}
              </TruncatedText>
            </div>
          </div>
        </h5>
        {titleEnhancer}
        {resolvedActions && (
          <div className={css({ marginLeft: 'auto', flexShrink: 0 })}>
            <ActionsButtons actions={resolvedActions} record={record ?? {}} loading={loading} />
          </div>
        )}
      </div>

      {children}
    </DetailHeaderContainer>
  );
}
