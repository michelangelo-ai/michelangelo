import { render, screen } from '@testing-library/react';
import { vi } from 'vitest';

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

  test('remeasures overflow when the anchor style changes and the text does not', () => {
    const addEventListener = vi.spyOn(window, 'addEventListener');
    const { rerender } = render(
      <TruncatedText overrides={{ Anchor: { style: { fontSize: '12px' } } }}>
        Pipeline name
      </TruncatedText>,
      buildWrapper([getBaseProviderWrapper()])
    );

    const resizeListeners = () =>
      addEventListener.mock.calls.filter(([eventName]) => eventName === 'resize').length;

    const beforeStyleChange = resizeListeners();

    rerender(
      <TruncatedText overrides={{ Anchor: { style: { fontSize: '40px' } } }}>
        Pipeline name
      </TruncatedText>
    );

    expect(resizeListeners()).toBeGreaterThan(beforeStyleChange);
    addEventListener.mockRestore();
  });
});
