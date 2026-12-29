// A small SDK for census.py --self-test. It is read, never compiled.
namespace Canary;

public sealed class Render : Calls
{
    internal Render() { }

    public async Task<byte[]> PdfAsync(RenderInput input, CancellationToken cancellationToken = default)
        => await Send(input);

    public Task<Stream> PdfStreamAsync(RenderInput? input, CancellationToken cancellationToken = default)
        => null!;

    public void FakeMethod() { }

    private Task<byte[]> Send(object body) => null!;

    internal void Retry() { }

    void Reset() { }
}

public class Calls
{
    protected void Count() { }
}

public sealed class Documents : IThumbnails { }

public interface IThumbnails
{
    Task<IReadOnlyList<Thumbnail>> ThumbnailsAsync(
        string id, ThumbnailOptions? options = null, CancellationToken cancellationToken = default);

    private void Cache() { }
}

public sealed record Auth
{
    public Task<Identity> WhoAmIAsync(
        CancellationToken cancellationToken = default, params RequestOptions[] options) => null!;
}

public sealed class PoliPage : IDisposable
{
    public Render Render { get; }
    public Documents Documents { get; }
    public Auth Auth { get; }
    public Render FakeNamespace { get; }

    public void FakeRaw() { }

    public void Dispose() { }
}
