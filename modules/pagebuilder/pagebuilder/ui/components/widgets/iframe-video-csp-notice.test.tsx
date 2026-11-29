import type { ReactElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';

import { IframeWidget } from './iframe-widget';
import { VideoWidget } from './video-widget';

const Iframe = IframeWidget.render as unknown as (props: Record<string, unknown>) => ReactElement;
const Video = VideoWidget.render as unknown as (props: Record<string, unknown>) => ReactElement;

describe('IframeWidget CSP editor notice', () => {
  it('shows the CSP notice in editor mode for external URLs', () => {
    const markup = renderToStaticMarkup(
      <Iframe
        {...IframeWidget.defaultProps}
        src="https://external.example/embed"
        puck={{ isEditing: true }}
      />,
    );
    expect(markup).toContain('data-testid="external-embed-csp-notice"');
    expect(markup).toContain('frame-src');
  });

  it('omits the CSP notice on public pages and for same-origin URLs', () => {
    const publicMarkup = renderToStaticMarkup(
      <Iframe
        {...IframeWidget.defaultProps}
        src="https://external.example/embed"
        puck={{ isEditing: false }}
      />,
    );
    expect(publicMarkup).not.toContain('external-embed-csp-notice');

    const localMarkup = renderToStaticMarkup(
      <Iframe {...IframeWidget.defaultProps} src="/embeds/chart.html" puck={{ isEditing: true }} />,
    );
    expect(localMarkup).not.toContain('external-embed-csp-notice');
  });
});

describe('VideoWidget CSP editor notice', () => {
  it('shows the CSP notice in editor mode for YouTube and Vimeo embeds', () => {
    const ytMarkup = renderToStaticMarkup(
      <Video
        {...VideoWidget.defaultProps}
        src="https://www.youtube.com/watch?v=dQw4w9WgXcQ"
        puck={{ isEditing: true }}
      />,
    );
    expect(ytMarkup).toContain('data-testid="external-embed-csp-notice"');
    expect(ytMarkup).toContain('frame-src');

    const vimeoMarkup = renderToStaticMarkup(
      <Video
        {...VideoWidget.defaultProps}
        src="https://vimeo.com/123456"
        puck={{ isEditing: true }}
      />,
    );
    expect(vimeoMarkup).toContain('data-testid="external-embed-csp-notice"');
  });

  it('omits the CSP notice on public pages and for direct video files', () => {
    const publicMarkup = renderToStaticMarkup(
      <Video
        {...VideoWidget.defaultProps}
        src="https://www.youtube.com/watch?v=dQw4w9WgXcQ"
        puck={{ isEditing: false }}
      />,
    );
    expect(publicMarkup).not.toContain('external-embed-csp-notice');

    const fileMarkup = renderToStaticMarkup(
      <Video {...VideoWidget.defaultProps} src="/media/clip.mp4" puck={{ isEditing: true }} />,
    );
    expect(fileMarkup).not.toContain('external-embed-csp-notice');
  });

  it('shows the CSP notice for protocol-relative and backslash external iframe URLs', () => {
    const Iframe = IframeWidget.render as React.ComponentType<Record<string, unknown>>;
    for (const url of ['//evil.example/embed', '\\\\evil.example/embed']) {
      const markup = renderToStaticMarkup(
        <Iframe {...IframeWidget.defaultProps} src={url} puck={{ isEditing: true }} />,
      );
      expect(markup).toContain('data-testid="external-embed-csp-notice"');
    }
  });
});
