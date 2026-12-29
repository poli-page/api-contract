// A small SDK for census.py --self-test. It is read, never compiled.

public final class Render extends Calls {
  Render() {}

  public byte[] pdf(RenderInput input) {
    return send(input);
  }

  public InputStream pdfStream(RenderInput input) {
    return null;
  }

  public void fakeMethod() {}

  private byte[] send(Object body) {
    return null;
  }

  static Object wireBody(ThumbnailOptions options) {
    return options;
  }
}

class Calls {
  protected void retry() {}
}

public interface RenderAsync {
  CompletableFuture<byte[]> pdf(RenderInput input);

  CompletableFuture<InputStream> pdfStream(RenderInput input);

  private void send() {}
}

public final class Documents implements Thumbnails {
  public byte[] downloadPdf(DocumentDescriptor descriptor) {
    return null;
  }
}

public interface Thumbnails {
  default List<Thumbnail> thumbnails(String id) {
    return List.of();
  }

  default List<Thumbnail> thumbnails(String id, @Nullable ThumbnailOptions options) {
    return List.of();
  }
}

public record Auth() {
  public Identity whoami(RequestOption... options) {
    return null;
  }
}

public final class PoliPage implements AutoCloseable {
  public Render render() {
    return null;
  }

  public Documents documents() {
    return null;
  }

  public Auth auth() {
    return null;
  }

  public Render fakeNamespace;

  public void fakeRaw() {}

  public void close() {}
}
