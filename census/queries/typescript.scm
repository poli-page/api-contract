; What census.py reads in a TypeScript file, by capture name:
; @declared a type; @owner with its @method and @params, @field or @base; @symbol an exported value;
; @alias with its @union, the string literals of which are error codes.

(interface_declaration name: (type_identifier) @declared)
(class_declaration name: (type_identifier) @declared)
(abstract_class_declaration name: (type_identifier) @declared)
(type_alias_declaration name: (type_identifier) @declared)

(interface_declaration name: (type_identifier) @owner
  body: (interface_body (method_signature
    name: (property_identifier) @method parameters: (_) @params)))
(interface_declaration name: (type_identifier) @owner
  body: (interface_body (property_signature
    name: (property_identifier) @method
    type: (type_annotation (function_type parameters: (_) @params)))))
; A `_` with a `class_body` is a class, abstract or not.
(_ name: (type_identifier) @owner
  body: (class_body [
    (method_definition name: (property_identifier) @method parameters: (_) @params)
    (abstract_method_signature name: (property_identifier) @method parameters: (_) @params)
  ]))
(_ name: (type_identifier) @owner
  body: (class_body (public_field_definition
    name: (property_identifier) @method
    value: (arrow_function [parameters: (_) @params parameter: (_) @params]))))
(_ name: (type_identifier) @owner
  body: (class_body (public_field_definition
    name: (property_identifier) @method
    type: (type_annotation (function_type parameters: (_) @params)))))

(interface_declaration name: (type_identifier) @owner
  body: (interface_body (property_signature name: (property_identifier) @field)))
(type_alias_declaration name: (type_identifier) @owner
  value: (object_type (property_signature name: (property_identifier) @field)))

(interface_declaration name: (type_identifier) @owner
  (extends_type_clause type: (_) @base))
(_ name: (type_identifier) @owner
  (class_heritage (extends_clause value: (_) @base)))

(type_alias_declaration name: (type_identifier) @alias value: (_) @union)

(program (export_statement declaration: (function_declaration name: (identifier) @symbol)))
(program (export_statement
  declaration: (lexical_declaration (variable_declarator name: (identifier) @symbol))))

; A client member that is no method and no field of an options type.
(_ name: (type_identifier) @owner
  body: (class_body (public_field_definition name: (property_identifier) @attribute) @member))
; `constructor(public a)`, `constructor(readonly a)`
(_ name: (type_identifier) @owner
  body: (class_body (method_definition
    parameters: (formal_parameters
      (_ [(accessibility_modifier) "readonly"] pattern: (identifier) @attribute) @member))))
