; What census.py reads in a Java file, by capture name:
; @declared a type; @owner with its @method and @params, @field (with its @member),
; @attribute or @base;
; @symbol a public method; @code with its @value, a public string constant.

(class_declaration name: (identifier) @declared)
(interface_declaration name: (identifier) @declared)
(record_declaration name: (identifier) @declared)
(enum_declaration name: (identifier) @declared)

(_ name: (identifier) @owner body: (class_body (method_declaration
  (modifiers "public") name: (identifier) @method parameters: (_) @params)))
; An interface's methods are public unless `private`.
(interface_declaration name: (identifier) @owner body: (interface_body (method_declaration
  name: (identifier) @method parameters: (_) @params)))

(record_declaration name: (identifier) @owner
  parameters: (formal_parameters (formal_parameter name: (identifier) @field)))
(_ name: (identifier) @owner body: (class_body (field_declaration
  (modifiers "public") declarator: (variable_declarator name: (identifier) @field)) @member))

(class_declaration name: (identifier) @owner superclass: (superclass (_) @base))
(_ name: (identifier) @owner interfaces: (super_interfaces (type_list (_) @base)))
(interface_declaration name: (identifier) @owner (extends_interfaces (type_list (_) @base)))

(method_declaration (modifiers "public") name: (identifier) @symbol)

(field_declaration [(modifiers "public" "static") (modifiers "static" "public")]
  declarator: (variable_declarator
    name: (identifier) @code value: (string_literal (string_fragment) @value)))
(interface_body (constant_declaration
  declarator: (variable_declarator
    name: (identifier) @code value: (string_literal (string_fragment) @value))) @member)

; A client member that is no method and no field of an options type.
(interface_declaration name: (identifier) @owner body: (interface_body (constant_declaration
  declarator: (variable_declarator name: (identifier) @attribute))))
