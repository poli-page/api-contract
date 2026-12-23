pub struct Render {
    inner: crate::Render,
}

impl Render {
    pub fn pdf(&self, input: crate::RenderInput) -> Result<Bytes, Error> {
        todo!()
    }

    pub fn pdf_stream(&self, input: &mut RenderInput) -> Result<Reader, Error> {
        todo!()
    }

    pub fn fake_method(&self) {}
}
