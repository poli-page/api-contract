# A small SDK for census.py --self-test. It is read, never loaded.
module Canary
  class Render < Calls
    attr_reader :client

    def initialize(client)
      @client = client
    end

    def pdf(project:, template:,
            fake_field: nil,
            idempotency_key: nil)
    end

    def fake_method; end

    def self.build = new(nil)

    private

    def send_body(body); end

    def render_body(**fields); end

    public

    def pdf_stream(project:, template:,
                   fake_field: nil,
                   idempotency_key: nil, &block)
    end

    private def retry_delay(attempt); end

    def count = 0

    private :count

    protected

    def reset; end
  end

  class Calls
    private

    def sleep_for(delay); end
  end

  class Documents
    private

    def cache; end

    public def thumbnails(id, *, **options); end
  end

  module Identified
    def whoami
    end
  end

  class Auth
    include Identified
  end

  class PoliPage
    attr_reader :render, :documents, :auth
    attr_reader :fake_namespace

    def initialize; end

    def fake_raw; end
  end
end
