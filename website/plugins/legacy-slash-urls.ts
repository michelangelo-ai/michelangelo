import {constants} from 'node:fs';
import {copyFile, mkdir} from 'node:fs/promises';
import {join} from 'node:path';
import type {Plugin} from '@docusaurus/types';

export default function legacySlashUrls(): Plugin {
  return {
    name: 'legacy-slash-urls',
    async postBuild({baseUrl, outDir, routesBuildMetadata, siteConfig}) {
      if (siteConfig.trailingSlash !== false) {
        return;
      }

      const flatRoutes = Object.keys(routesBuildMetadata).filter(
        (pathname) =>
          pathname.startsWith(baseUrl) &&
          !pathname.endsWith('/') &&
          !/\.html?$/i.test(pathname),
      );

      // Serve the page at the old URL without reversing any cached Pages redirect.
      await Promise.all(flatRoutes.map(async (pathname) => {
        const directory = join(outDir, pathname.slice(baseUrl.length));
        await mkdir(directory, {recursive: true});
        await copyFile(
          `${directory}.html`,
          join(directory, 'index.html'),
          constants.COPYFILE_EXCL,
        );
      }));
    },
  };
}
