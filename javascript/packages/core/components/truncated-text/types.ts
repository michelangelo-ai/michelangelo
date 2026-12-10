import type { PopoverOverrides } from 'baseui/tooltip';
import type { ReactNode } from 'react';
import type { StyleObject } from 'styletron-react';

export type Props = {
  children: ReactNode | string;
  overrides?: {
    /**
     * Styles merged onto the container that clips the text.
     * Use this for typography that must follow the truncated string, such as a page title.
     */
    Anchor?: {
      style?: StyleObject;
    };
    Tooltip?: PopoverOverrides;
  };
};
