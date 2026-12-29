// A small SDK for census.py --self-test. It is read, never compiled.
package canary

import "context"

type RenderInput struct {
	Project, Template string
	FakeField         string `json:"fakeField,omitempty"`
	retries           int
}

type ThumbnailOptions struct {
	Width int `json:"width,omitempty"`
}

type Render struct{ client *Client }

func (r *Render) PDF(ctx context.Context, in RenderInput, opts ...option.RenderOption) ([]byte, error) {
	return r.send(in)
}

func (r *Render) PDFStream(ctx context.Context, in *RenderInput, opts ...option.RenderOption) error {
	return nil
}

func (r *Render) FakeMethod(ctx context.Context) {}

func (r *Render) send(body any) ([]byte, error) { return nil, nil }

type Documents struct{ client *Client }

func (d *Documents) Thumbnails(
	ctx context.Context, id string, options ThumbnailOptions, opts ...option.RequestOption,
) ([]Thumbnail, error) {
	return nil, nil
}

type identified struct{}

func (identified) Whoami(ctx context.Context, opts ...option.RequestOption) error { return nil }

type Auth struct{ *identified }

type PoliPage struct {
	Render        *Render
	Documents     *Documents
	Auth          *Auth
	FakeNamespace *Render
}

func (p *PoliPage) FakeRaw(ctx context.Context) {}
