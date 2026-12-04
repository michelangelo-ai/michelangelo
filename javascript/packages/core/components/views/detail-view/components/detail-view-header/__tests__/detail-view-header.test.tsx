import { render, screen } from '@testing-library/react';
import { createTheme } from 'baseui';

import { buildWrapper } from '#core/test/wrappers/build-wrapper';
import { getBaseProviderWrapper } from '#core/test/wrappers/get-base-provider-wrapper';
import { getRouterWrapper } from '#core/test/wrappers/get-router-wrapper';
import { DetailViewHeader } from '../detail-view-header';

const theme = createTheme({});

describe('DetailViewHeader', () => {
  it('renders the title with heading typography on the truncation container', () => {
    render(
      <DetailViewHeader title="weekly-training-pipeline" />,
      buildWrapper([getBaseProviderWrapper(), getRouterWrapper()])
    );

    expect(screen.getByRole('heading', { level: 5 })).toBeInTheDocument();
    expect(screen.getByText('weekly-training-pipeline').parentElement).toHaveStyle({
      fontSize: theme.typography.HeadingSmall.fontSize,
      fontWeight: String(theme.typography.HeadingSmall.fontWeight),
    });
  });
});
