import { render, screen } from '@testing-library/react';

import { buildWrapper } from '#core/test/wrappers/build-wrapper';
import { getBaseProviderWrapper } from '#core/test/wrappers/get-base-provider-wrapper';
import { TruncatedText } from '../truncated-text';

describe('TruncatedText', () => {
  test('renders short text', () => {
    render(<TruncatedText>test</TruncatedText>, buildWrapper([getBaseProviderWrapper()]));

    expect(screen.getByText('test')).toBeInTheDocument();
  });

  test('applies anchor style overrides to the clipping container', () => {
    render(
      <TruncatedText overrides={{ Anchor: { style: { fontSize: '20px', fontWeight: 700 } } }}>
        Pipeline name
      </TruncatedText>,
      buildWrapper([getBaseProviderWrapper()])
    );

    expect(screen.getByText('Pipeline name').parentElement).toHaveStyle({
      fontSize: '20px',
      fontWeight: '700',
    });
  });
});
