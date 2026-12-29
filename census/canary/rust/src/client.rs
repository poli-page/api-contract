// A small SDK for census.py --self-test. It is read, never compiled.

pub struct RenderInput {
    pub project: String,
    pub template: String,
    pub fake_field: Option<String>,
    pub idempotency_key: Option<String>,
    pub(crate) trace: Option<String>,
    retries: u32,
}

pub struct ThumbnailOptions {
    pub width: Option<u32>,
}

pub struct Render {
    inner: Arc<Inner>,
}

impl Render {
    pub(crate) fn new(inner: Arc<Inner>) -> Self {
        Self { inner }
    }

    pub async fn pdf(&self, input: RenderInput) -> Result<Bytes, Error> {
        self.send(&input).await
    }

    pub async fn pdf_stream<'a>(&'a self, mut input: &'a RenderInput) -> Result<Stream, Error> {
        todo!()
    }

    pub fn fake_method(&self) {}

    fn send(&self, body: &RenderInput) {}
}

impl std::fmt::Debug for Render {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        Ok(())
    }
}

pub struct Documents;

impl Documents {
    pub async fn thumbnails(&self, id: &str, options: Option<ThumbnailOptions>) {}
}

pub struct Auth;

impl Auth {
    pub async fn whoami(&self) {}

    pub(super) fn refresh(&self) {}
}

pub struct PoliPage {
    pub render: Render,
    pub documents: Documents,
    pub auth: Auth,
    pub fake_namespace: Render,
    inner: Arc<Inner>,
}

impl PoliPage {
    pub fn new(key: &str) -> Self {
        todo!()
    }

    pub fn fake_raw(&self) {}
}
