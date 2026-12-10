import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createTheme } from 'baseui';
import { Client as Styletron } from 'styletron-engine-atomic';
import { Provider as StyletronProvider } from 'styletron-react';
import { vi } from 'vitest';

import { buildWrapper } from '#core/test/wrappers/build-wrapper';
import { getBaseProviderWrapper } from '#core/test/wrappers/get-base-provider-wrapper';
import { getRouterWrapper } from '#core/test/wrappers/get-router-wrapper';
import { ThemeProvider } from '#core/themes/theme-provider';
import { DetailViewHeader } from '../detail-view-header';

const theme = createTheme({});
const styletron = new Styletron();
const title = 'weekly-training-pipeline';

function headingTheme(fontSize: string) {
  return {
    ...theme,
    typography: {
      ...theme.typography,
      HeadingSmall: {
        ...theme.typography.HeadingSmall,
        fontSize,
      },
    },
  };
}

function HeaderHarness({ fontSize }: { fontSize: string }) {
  const RouterWrapper = getRouterWrapper();

  return (
    <StyletronProvider value={styletron}>
      <ThemeProvider theme={headingTheme(fontSize)}>
        <RouterWrapper>
          <DetailViewHeader title={title} />
        </RouterWrapper>
      </ThemeProvider>
    </StyletronProvider>
  );
}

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

  it('shows the title tooltip only while the text overflows, including after the heading style changes', async () => {
    let textFits = true;
    const scrollWidth = vi
      .spyOn(HTMLElement.prototype, 'scrollWidth', 'get')
      .mockImplementation(() => (textFits ? 80 : 240));
    const clientWidth = vi
      .spyOn(HTMLElement.prototype, 'clientWidth', 'get')
      .mockImplementation(() => 120);
    const user = userEvent.setup();
    const { rerender } = render(<HeaderHarness fontSize="12px" />);

    const hoverTitle = async () => {
      const titleNode = screen.getAllByText(title)[0];
      if (!titleNode.parentElement) throw new Error('title container missing');
      await user.hover(titleNode.parentElement);
    };

    try {
      await hoverTitle();
      await expect(screen.findByRole('tooltip', {}, { timeout: 500 })).rejects.toThrow();

      textFits = false;
      rerender(<HeaderHarness fontSize="32px" />);
      await hoverTitle();
      expect(await screen.findByRole('tooltip')).toHaveTextContent(title);

      textFits = true;
      rerender(<HeaderHarness fontSize="12px" />);
      await hoverTitle();
      await expect(screen.findByRole('tooltip', {}, { timeout: 500 })).rejects.toThrow();
    } finally {
      scrollWidth.mockRestore();
      clientWidth.mockRestore();
    }
  });
});
