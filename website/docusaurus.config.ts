import {themes as prismThemes} from 'prism-react-renderer';
import type {Config} from '@docusaurus/types';
import type * as Preset from '@docusaurus/preset-classic';
import legacySlashUrls from './plugins/legacy-slash-urls';

const config: Config = {
  title: 'Michelangelo AI',
  tagline: 'ML Platform Documentation',
  favicon: 'img/favicon.svg',

  future: {
    v4: {
      removeLegacyPostBuildHeadAttribute: true,
      useCssCascadeLayers: true,
      fasterByDefault: true,
    },
    faster: {
      gitEagerVcs: false,
    },
  },

  url: 'https://michelangelo-ai.org',
  baseUrl: '/',
  trailingSlash: false,
  organizationName: 'michelangelo-ai',
  projectName: 'michelangelo',

  headTags: [
    {
      tagName: 'link',
      attributes: {
        rel: 'preconnect',
        href: 'https://tb-static.uber.com',
        crossorigin: 'anonymous',
      },
    },
  ],

  // In CI lint mode, use 'warn' so all broken links are reported at once
  // rather than failing on the first one. The workflow fails the build after
  // annotating every broken link.
  onBrokenLinks: process.env.CI_LINT === 'true' ? 'warn' : 'throw',

  markdown: {
    format: 'md',
    hooks: {
      onBrokenMarkdownLinks: process.env.CI_LINT === 'true' ? 'warn' : 'throw',
    },
  },

  i18n: {
    defaultLocale: 'en',
    locales: ['en'],
  },

  plugins: [legacySlashUrls],

  presets: [
    [
      'classic',
      {
        docs: {
          path: '../docs',
          routeBasePath: '/docs',
          sidebarPath: './sidebars.ts',
          editUrl: 'https://github.com/michelangelo-ai/michelangelo/tree/main/website/',
        },
        blog: {
          blogDescription:
            'Announcements and updates from Michelangelo AI, the open-source machine learning platform for training, deploying, and monitoring models.',
          showReadingTime: false,
          blogSidebarCount: 0,
          postsPerPage: 'ALL',
        },
        theme: {
          customCss: './src/css/custom.css',
        },
      } satisfies Preset.Options,
    ],
  ],

  themeConfig: {
    image: 'img/michelangelo-social-card.png',
    colorMode: {
      defaultMode: 'dark',
      disableSwitch: false,
      respectPrefersColorScheme: true,
    },
    navbar: {
      title: 'Michelangelo AI',
      logo: {
        alt: 'Michelangelo Logo',
        src: 'img/logo.svg',
      },
      items: [
        {
          type: 'docSidebar',
          sidebarId: 'docsSidebar',
          position: 'left',
          label: 'Docs',
        },
        {
          to: '/blog',
          label: 'Blog',
          position: 'left',
        },
        {
          href: 'https://github.com/michelangelo-ai/michelangelo',
          label: 'GitHub',
          position: 'right',
          className: 'header-github-link',
          'aria-label': 'GitHub repository',
        },
      ],
    },
    footer: {
      style: 'dark',
      links: [
        {
          title: 'Docs',
          items: [
            {
              label: 'Getting Started',
              to: '/docs',
            },
          ],
        },
        {
          title: 'More',
          items: [
            {
              label: 'GitHub',
              href: 'https://github.com/michelangelo-ai/michelangelo',
            },
          ],
        },
      ],
      copyright: `Copyright © ${new Date().getFullYear()} Michelangelo AI.`,
    },
    prism: {
      theme: prismThemes.github,
      darkTheme: prismThemes.dracula,
      additionalLanguages: ['go', 'python', 'bash', 'yaml', 'json'],
    },
    algolia: {
      appId: 'VHQ78WWU1A',
      apiKey: '29f48511d08dbcbe1c808676879f24eb',
      indexName: 'docs-crawler',
      contextualSearch: true,
    },
  } satisfies Preset.ThemeConfig,
};

export default config;
