// A small SDK for census.py --self-test. It is read, never compiled.

interface RequestOptions<Signal> {
	signal?: Signal;
	idempotencyKey?: string;
}

export interface RenderInput extends RequestOptions<AbortSignal> {
	project: string;
	template: string;
	fakeField?: string;
}

export interface ThumbnailOptions {
	width?: number;
}

export interface DocumentsRequestOptions {
	signal?: AbortSignal;
}

export type AuthRequestOptions = {
	signal?: AbortSignal;
};

export interface RenderNamespace {
	pdf(input: RenderInput): unknown;
	pdfStream(input: RenderInput): unknown;
	fakeMethod(input: DocumentsRequestOptions): unknown;
}

export interface DocumentsNamespace {
	thumbnails(
		id: string,
		options?: ThumbnailOptions, // unset ones take the API defaults
		requestOptions?: DocumentsRequestOptions
	): unknown;
	verifyBytes(bytes: Uint8Array, options?: DocumentsRequestOptions): unknown;
}

class Identified {
	public whoami(this: AuthNamespace, options?: AuthRequestOptions): unknown {
		return this.send(options);
	}
}

export class AuthNamespace extends Identified {
	#key = '';

	constructor(private readonly client: unknown) {
		super();
	}

	private send(options: unknown): unknown {
		return [this.client, this.#key, options];
	}
}

export class PoliPage {
	readonly render: RenderNamespace;
	readonly documents: DocumentsNamespace;
	readonly auth: AuthNamespace;
	readonly fakeNamespace: RenderNamespace;
	fakeRaw(input: RenderInput): unknown {} // fake
}
